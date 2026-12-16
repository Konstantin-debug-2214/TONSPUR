"""Update test of the installer, run by build.ps1 after Inno Setup.

    uv run python packaging/update_test.py <ISCC.exe> [packaging/tonspur.iss]

Covers an update over an older installation: the installer runs into a folder that
already holds a Tonspur with an older tonspur-1.0.0.dist-info and a file the new
version no longer has. Afterwards nothing of the old bundle may be left, and both
programs must report the version of pyproject.toml at runtime (the checks of
packaging/smoke_test.py). In a folder that is not a Tonspur installation, the
installer must delete nothing. The settings of the user (HKCU\\Software\\Tonspur) must
not change.

It builds the test variant of the installer (/DUpdateTest /DFast: another AppId,
no uninstaller, no shortcuts) and installs it silently into temporary folders, so a
real installation of Tonspur on this computer is never touched. Needs dist/Tonspur
(PyInstaller). Windows only; uses nothing but the standard library.
"""

import shutil
import subprocess
import sys
import tempfile
import tomllib
import winreg
from pathlib import Path

from smoke_test import SmokeError, check, check_versions

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "dist" / "Tonspur"
SETUP = ROOT / "build" / "update-test" / "Tonspur-UpdateTest.exe"
SETTINGS_KEY = r"Software\Tonspur"
OLD_METADATA = "tonspur-1.0.0.dist-info"
OBSOLETE = "obsolete-of-1.0.0.dll"  # stands for any file a newer version no longer has


def build_setup(iscc: Path, script: Path, version: str) -> None:
    subprocess.run(
        [iscc, f"/DAppVersion={version}", "/DFast", "/DUpdateTest", "/Q", script],
        check=True,
    )
    check(SETUP.is_file(), f"ISCC built no {SETUP}")


def install(folder: Path, log: Path) -> None:
    done = subprocess.run(
        [SETUP, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", f"/DIR={folder}", f"/LOG={log}"],
        check=False,
        timeout=600,
    )
    check(done.returncode == 0, f"setup ended with {done.returncode}, see {log}")


def settings_snapshot() -> dict[str, list[tuple[str, object, int]]]:
    """Every value under HKCU\\Software\\Tonspur, key by key; empty if there is none."""
    snapshot: dict[str, list[tuple[str, object, int]]] = {}

    def walk(path: str) -> None:
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path)
        except FileNotFoundError:
            return
        with key:
            subkeys, values, _ = winreg.QueryInfoKey(key)
            snapshot[path] = sorted(winreg.EnumValue(key, index) for index in range(values))
            names = [winreg.EnumKey(key, index) for index in range(subkeys)]
        for name in names:
            walk(f"{path}\\{name}")

    walk(SETTINGS_KEY)
    return snapshot


def old_installation(folder: Path, version: str) -> None:
    """A Tonspur as an older version left it: the program, its bundle with the metadata
    of 1.0.0 next to it, and a file that is gone in the new version."""
    shutil.copytree(BUNDLE, folder)
    internal = folder / "_internal"
    shutil.copytree(internal / f"tonspur-{version}.dist-info", internal / OLD_METADATA)
    metadata = internal / OLD_METADATA / "METADATA"
    text = metadata.read_text(encoding="utf-8")
    metadata.write_text(text.replace(f"Version: {version}", "Version: 1.0.0"), encoding="utf-8")
    (internal / OBSOLETE).write_bytes(b"left over")
    (folder / "licenses").mkdir()
    (folder / "licenses" / "Old-LICENSE.txt").write_text("left over", encoding="utf-8")


def check_update(folder: Path, log: Path, version: str) -> None:
    old_installation(folder, version)
    # The case must show the old error before the update, else it proves nothing.
    try:
        check_versions(folder, version)
    except SmokeError:
        pass
    else:
        raise SmokeError("the old installation does not show the old error")

    install(folder, log)

    internal = folder / "_internal"
    check(not (internal / OLD_METADATA).exists(), f"{OLD_METADATA} is still there")
    check(not (internal / OBSOLETE).exists(), f"{OBSOLETE} is still there")
    check(not (folder / "licenses" / "Old-LICENSE.txt").exists(), "an old license is still there")
    check((folder / "licenses" / "Tonspur-LICENSE.txt").is_file(), "the licenses are missing")
    check_versions(folder, version)


def check_foreign_folder(folder: Path, log: Path) -> None:
    """A folder chosen by hand that belongs to something else keeps its _internal."""
    foreign = folder / "_internal" / "belongs-to-another-program.txt"
    foreign.parent.mkdir(parents=True)
    foreign.write_text("keep me", encoding="utf-8")

    install(folder, log)

    check(foreign.is_file(), "the installer deleted _internal of another program")


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args:
        print(__doc__, file=sys.stderr)
        return 2
    iscc = Path(args[0])
    script = Path(args[1]) if len(args) > 1 else ROOT / "packaging" / "tonspur.iss"
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    version = project["project"]["version"]
    try:
        check(sys.platform == "win32", "the installer is a Windows program")
        check(BUNDLE.is_dir(), f"no {BUNDLE}: run PyInstaller first")
        build_setup(iscc, script, version)
        print("ok  test installer built")
        settings_before = settings_snapshot()
        with tempfile.TemporaryDirectory(prefix="tonspur-update-") as temp:
            check_update(Path(temp) / "Tonspur", Path(temp) / "update.log", version)
            print(f"ok  update over {OLD_METADATA}: nothing old left, version {version}")
            check_foreign_folder(Path(temp) / "Fremd", Path(temp) / "foreign.log")
            print("ok  a folder of another program keeps its _internal")
        check(settings_snapshot() == settings_before, "the settings of the user changed")
        print("ok  settings of the user unchanged")
    except SmokeError as error:
        print(f"FAILED  {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
