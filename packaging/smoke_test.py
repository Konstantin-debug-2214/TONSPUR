"""Smoke test of the built bundle (dist/Tonspur), run by build.ps1 after PyInstaller.

    uv run python packaging/smoke_test.py [dist/Tonspur]

It checks what only shows in the bundle: the files are there, both programs carry the
version of pyproject.toml in their version resource and read it at runtime (--version,
the same source as the info field), tonspur.exe converts a file with the bundled binaries
(PATH holds only Windows itself; the ffmpeg processes are looked at while they run),
no console window opens while it does so, and tonspur-gui.exe starts, shows its
window and closes without an error. Windows only; uses nothing but the standard library.
The window of the GUI appears on the screen for a moment.

Also for an installed copy, e.g. after an update over an older version:

    uv run python packaging/smoke_test.py "$env:LOCALAPPDATA/Programs/Tonspur"
"""

import ctypes
import os
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BINARIES = ("ffmpeg.exe", "ffprobe.exe", "fpcalc.exe")
FONTS = 6
CONSOLE_CLASSES = ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS")
WM_CLOSE = 0x0010
TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TEST_SECONDS = 600  # long enough to look at the ffmpeg processes while they run

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
version_dll = ctypes.WinDLL("version", use_last_error=True)

kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]


class SmokeError(Exception):
    pass


def check(condition: object, message: str) -> None:
    if not condition:
        raise SmokeError(message)


# --- Windows: windows, processes, version resources -------------------------------


def visible_windows() -> list[tuple[int, int, str, str]]:
    """(handle, process id, class name, title) of every visible top-level window."""
    found: list[tuple[int, int, str, str]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(handle: int, _: int) -> bool:
        if user32.IsWindowVisible(handle):
            process = wintypes.DWORD()
            user32.GetWindowThreadProcessId(handle, ctypes.byref(process))
            name = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(handle, name, 256)
            title = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(handle, title, 512)
            found.append((handle, process.value, name.value, title.value))
        return True

    user32.EnumWindows(visit, 0)
    return found


def console_windows() -> set[int]:
    return {handle for handle, _, name, _ in visible_windows() if name in CONSOLE_CLASSES}


class _ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def child_images(parent: int) -> set[Path]:
    """The executables of the processes that ``parent`` has started and that still run."""
    images: set[Path] = set()
    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    entry = _ProcessEntry()
    entry.dwSize = ctypes.sizeof(_ProcessEntry)
    more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
    while more:
        if entry.th32ParentProcessID == parent:
            handle = kernel32.OpenProcess(
                PROCESS_QUERY_LIMITED_INFORMATION, False, entry.th32ProcessID
            )
            if handle:
                path = ctypes.create_unicode_buffer(1024)
                size = wintypes.DWORD(1024)
                if kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
                    images.add(Path(path.value))
                kernel32.CloseHandle(handle)
        more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    kernel32.CloseHandle(snapshot)
    return images


def file_version(path: Path) -> str:
    """The file version of the version resource of an exe, e.g. "1.0.0.0"."""
    size = version_dll.GetFileVersionInfoSizeW(str(path), None)
    check(size, f"{path.name} has no version resource")
    data = ctypes.create_string_buffer(size)
    check(version_dll.GetFileVersionInfoW(str(path), 0, size, data), "version resource unreadable")
    info = ctypes.c_void_p()
    length = wintypes.UINT()
    check(
        version_dll.VerQueryValueW(data, "\\", ctypes.byref(info), ctypes.byref(length)),
        "version resource without fixed info",
    )
    numbers = (wintypes.DWORD * 13).from_address(info.value or 0)
    most, least = numbers[2], numbers[3]  # dwFileVersionMS, dwFileVersionLS
    return f"{most >> 16}.{most & 0xFFFF}.{least >> 16}.{least & 0xFFFF}"


def plain_environment() -> dict[str, str]:
    """An environment whose PATH holds only Windows: no ffmpeg from elsewhere, and no
    key for the online search."""
    keep = ("SYSTEMROOT", "SYSTEMDRIVE", "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA")
    environment = {name: os.environ[name] for name in keep if name in os.environ}
    system_root = environment.get("SYSTEMROOT", r"C:\Windows")
    environment["PATH"] = f"{system_root}\\System32;{system_root}"
    return environment


def wait_for(condition: Callable[[], object], seconds: float, what: str) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        check(time.monotonic() < deadline, f"timed out after {seconds:g} s: {what}")
        time.sleep(0.05)


# --- The checks -------------------------------------------------------------------


def check_files(bundle: Path) -> None:
    internal = bundle / "_internal"
    wanted = [bundle / "tonspur-gui.exe", bundle / "tonspur.exe"]
    wanted += [internal / "bin" / name for name in BINARIES]
    wanted += [internal / "PySide6" / "plugins" / "platforms" / "qwindows.dll"]
    for path in wanted:
        check(path.is_file(), f"missing: {path}")
    fonts = list((internal / "tonspur" / "gui" / "fonts").glob("*.ttf"))
    check(len(fonts) == FONTS, f"{len(fonts)} fonts instead of {FONTS}")
    plugins = list((internal / "PySide6" / "plugins" / "multimedia").glob("*.dll"))
    check(plugins, "no QtMultimedia plugins")
    check((internal / "PySide6" / "Qt6Multimedia.dll").is_file(), "Qt6Multimedia.dll missing")


def check_versions(bundle: Path, version: str) -> None:
    """The version resource of both programs (written by the spec from pyproject.toml)
    and the version each program reads itself at runtime from the package metadata, the
    one the info field and --version show (tonspur.core.about.app_version)."""
    for name in ("tonspur-gui.exe", "tonspur.exe"):
        found = file_version(bundle / name)
        check(found == f"{version}.0", f"{name} has version {found}, not {version}")
    for name, program in (("tonspur-gui.exe", "tonspur-gui"), ("tonspur.exe", "tonspur")):
        shown = subprocess.run(
            [bundle / name, "--version"],
            capture_output=True,
            text=True,
            env=plain_environment(),
            timeout=60,
            check=False,
        )
        said = shown.stdout.strip()
        check(
            shown.returncode == 0 and said == f"{program} {version}",
            f"{name} --version says {said!r} (exit code {shown.returncode}), "
            f"not {program} {version}",
        )
    # The usual reason for a wrong version at runtime: a second tonspur-*.dist-info, left
    # behind by an update that did not clear _internal; the first in the folder wins.
    metadata = sorted(path.name for path in (bundle / "_internal").glob("tonspur-*.dist-info"))
    check(
        metadata == [f"tonspur-{version}.dist-info"],
        f"package metadata {metadata}, not exactly tonspur-{version}.dist-info",
    )


def check_conversion(bundle: Path, folder: Path) -> None:
    """Convert with tonspur.exe, started without a console as the GUI would be."""
    ffmpeg = bundle / "_internal" / "bin" / "ffmpeg.exe"
    source = folder / "Tést Datei.wav"
    subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi"]
        + ["-i", f"sine=frequency=440:duration={TEST_SECONDS}", source],
        check=True,
        stdin=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    consoles_before = console_windows()
    process = subprocess.Popen(
        [bundle / "tonspur.exe", "convert", source, "--format", "mp3", "--normalize"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=folder,
        env=plain_environment(),
        # No console of its own: a child that asked for one would open a window.
        creationflags=subprocess.DETACHED_PROCESS,
    )
    children: set[Path] = set()
    new_consoles: set[int] = set()
    while process.poll() is None:
        children |= child_images(process.pid)
        new_consoles |= console_windows() - consoles_before
        time.sleep(0.01)
    out, err = (stream.decode("utf-8", "replace") for stream in process.communicate())
    check(process.returncode == 0, f"tonspur.exe convert failed ({process.returncode}): {err}")
    target = source.with_suffix(".mp3")
    check(target.is_file() and target.stat().st_size > 100_000, f"no result: {out!r}")
    check(str(target) in out, f"stdout does not name the new file: {out!r}")

    tools = {path for path in children if path.name.lower() in BINARIES}
    check(tools, "no ffmpeg process was seen; make the test file longer")
    bin_folder = (bundle / "_internal" / "bin").resolve()
    outside = [str(path) for path in tools if path.resolve().parent != bin_folder]
    check(not outside, f"binaries from outside the bundle were used: {outside}")
    check(not new_consoles, "a console window opened during the conversion")


def check_gui(bundle: Path) -> None:
    process = subprocess.Popen([bundle / "tonspur-gui.exe"], env=plain_environment())
    try:

        def windows() -> list[tuple[int, str]]:
            return [
                (handle, title)
                for handle, owner, _, title in visible_windows()
                if owner == process.pid
            ]

        def started() -> bool:
            check(process.poll() is None, f"tonspur-gui.exe ended at once ({process.returncode})")
            return bool(windows())

        wait_for(started, 60, "the window of tonspur-gui.exe")
        time.sleep(3)  # an error at start would show by now
        check(process.poll() is None, "tonspur-gui.exe ended shortly after its start")
        titles = [title for _, title in windows()]
        check(titles == ["Tonspur"], f"unexpected windows: {titles}")
        for handle, _ in windows():
            user32.PostMessageW(handle, WM_CLOSE, 0, 0)
        wait_for(lambda: process.poll() is not None, 30, "tonspur-gui.exe to close")
        check(process.returncode == 0, f"tonspur-gui.exe ended with {process.returncode}")
    finally:
        if process.poll() is None:
            process.kill()


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    bundle = Path(args[0] if args else ROOT / "dist" / "Tonspur").resolve()
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    version = project["project"]["version"]
    try:
        check(sys.platform == "win32", "the bundle is a Windows program")
        check_files(bundle)
        print("ok  files: programs, binaries, fonts, Qt plugins")
        check_versions(bundle, version)
        print(f"ok  version {version} in both programs")
        with tempfile.TemporaryDirectory(prefix="tonspur-smoke-") as folder:
            check_conversion(bundle, Path(folder))
        print("ok  tonspur.exe convert: bundled binaries, no console window")
        check_gui(bundle)
        print("ok  tonspur-gui.exe starts and closes")
    except SmokeError as error:
        print(f"FAILED  {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
