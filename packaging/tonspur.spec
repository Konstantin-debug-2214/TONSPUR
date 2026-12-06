# PyInstaller build of Tonspur: one folder (onedir) with two programs that share
# their libraries.
#
#     uv run pyinstaller packaging/tonspur.spec --noconfirm
#
# Result: dist/Tonspur/tonspur-gui.exe (no console), dist/Tonspur/tonspur.exe (CLI)
# and dist/Tonspur/_internal/ with Python, Qt, the fonts and, in bin/, ffmpeg,
# ffprobe and fpcalc from vendor/. The version comes from pyproject.toml.

import tomllib
from pathlib import Path

from PyInstaller.utils.hooks import copy_metadata
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VarFileInfo,
    VarStruct,
    VSVersionInfo,
)

ROOT = Path(SPECPATH).parent  # noqa: F821 (SPECPATH is set by PyInstaller)
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
ICON = str(ROOT / "packaging" / "tonspur.ico")
BINARIES = ("ffmpeg.exe", "ffprobe.exe", "fpcalc.exe")

missing = [name for name in BINARIES if not (ROOT / "vendor" / name).is_file()]
if missing:
    raise SystemExit(f"vendor/ is incomplete, missing: {', '.join(missing)}")


def version_info(file_name: str, description: str) -> VSVersionInfo:
    """The version resource of an exe, as Explorer shows it under "Details"."""
    numbers = tuple(int(part) for part in VERSION.split(".")[:3]) + (0,)
    strings = [
        StringStruct("CompanyName", "Tonspur"),
        StringStruct("FileDescription", description),
        StringStruct("FileVersion", VERSION),
        StringStruct("InternalName", Path(file_name).stem),
        StringStruct("OriginalFilename", file_name),
        StringStruct("ProductName", "Tonspur"),
        StringStruct("ProductVersion", VERSION),
    ]
    return VSVersionInfo(
        ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
        kids=[
            StringFileInfo([StringTable("040704B0", strings)]),  # German, Unicode
            VarFileInfo([VarStruct("Translation", [0x0407, 1200])]),
        ],
    )


# The external programs are data to PyInstaller: copied as they are, into bin/.
datas = [(str(ROOT / "vendor" / name), "bin") for name in BINARIES]
datas += [(str(ROOT / "src" / "tonspur" / "gui" / "fonts"), "tonspur/gui/fonts")]
datas += [(str(ROOT / "src" / "tonspur" / "locale"), "tonspur/locale")]  # translations (*.po)
datas += copy_metadata("tonspur")  # importlib.metadata.version("tonspur")

common = {
    "pathex": [str(ROOT / "src")],
    "datas": datas,
    "excludes": ["tkinter", "pytest", "mypy", "ruff"],
    "noarchive": False,
}

gui = Analysis([str(ROOT / "packaging" / "entry_gui.py")], **common)  # noqa: F821
cli = Analysis([str(ROOT / "packaging" / "entry_cli.py")], **common)  # noqa: F821

gui_exe = EXE(  # noqa: F821
    PYZ(gui.pure),  # noqa: F821
    gui.scripts,
    exclude_binaries=True,
    name="tonspur-gui",
    console=False,
    icon=ICON,
    version=version_info("tonspur-gui.exe", "Tonspur"),
    upx=False,
)
cli_exe = EXE(  # noqa: F821
    PYZ(cli.pure),  # noqa: F821
    cli.scripts,
    exclude_binaries=True,
    name="tonspur",
    console=True,
    icon=ICON,
    version=version_info("tonspur.exe", "Tonspur (Kommandozeile)"),
    upx=False,
)

COLLECT(  # noqa: F821
    gui_exe,
    cli_exe,
    gui.binaries,
    gui.datas,
    cli.binaries,
    cli.datas,
    name="Tonspur",
    upx=False,
)
