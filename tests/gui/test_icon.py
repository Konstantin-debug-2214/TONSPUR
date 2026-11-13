"""The app icon as drawn and as the files for the exe and the installer."""

import struct
from pathlib import Path

from PySide6.QtCore import QByteArray, QSize
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from tonspur.gui import icon, theme
from tonspur.gui.icon import ICON_SIZES, app_icon, ico_bytes, icon_image

ROOT = Path(__file__).resolve().parents[2]
ICO_FILE = ROOT / "packaging" / "tonspur.ico"
PNG_FILE = ROOT / "docs" / "icon.png"


def entries(data: bytes) -> list[tuple[int, int, int, int, int]]:
    """(width, height, bits per pixel, size, offset) of every picture of an .ico."""
    reserved, kind, count = struct.unpack_from("<HHH", data)
    assert (reserved, kind) == (0, 1), "an icon file"
    found = []
    for index in range(count):
        width, height, _, _, planes, bits, size, offset = struct.unpack_from(
            "<BBBBHHII", data, 6 + 16 * index
        )
        assert planes == 1
        found.append((width or 256, height or 256, bits, size, offset))
    return found


def test_icon_is_an_accent_tile_with_a_white_ring(qapp: QApplication) -> None:
    assert ICON_SIZES == (16, 24, 32, 48, 64, 128, 256)
    image = icon_image(256)

    assert image.pixelColor(0, 0).alpha() == 0, "rounded corners"
    assert image.pixelColor(128, 20) == QColor(theme.ACCENT), "the tile"
    assert image.pixelColor(128, 128) == QColor(theme.ACCENT), "inside the ring"
    assert image.pixelColor(128 + 51, 128) == QColor(theme.SURFACE), "the ring"
    assert app_icon().availableSizes() == [QSize(size, size) for size in ICON_SIZES]


def test_ico_holds_every_size(qapp: QApplication) -> None:
    data = ico_bytes()

    found = entries(data)
    assert [(width, height, bits) for width, height, bits, _, _ in found] == [
        (size, size, 32) for size in ICON_SIZES
    ]
    assert found[-1][4] + found[-1][3] == len(data), "the pictures fill the file"
    for width, _, _, size, offset in found:
        picture = data[offset : offset + size]
        if width == 256:
            assert picture.startswith(b"\x89PNG"), "the large one is compressed"
            decoded = QImage.fromData(QByteArray(picture))
            assert decoded.convertToFormat(QImage.Format.Format_ARGB32) == icon_image(256)
        else:
            header, bitmap_width, double_height = struct.unpack_from("<Iii", picture)
            assert (header, bitmap_width, double_height) == (40, width, 2 * width)
            # The first stored row is the bottom one; its middle pixel is the tile.
            blue, green, red, alpha = picture[40 + 4 * (width // 2) :][:4]
            assert QColor(red, green, blue, alpha) == QColor(theme.ACCENT)
    # Qt reads the file as well, all sizes of it.
    assert not QImage.fromData(QByteArray(data), "ICO").isNull()


def test_committed_files_are_the_drawn_icon(qapp: QApplication) -> None:
    hint = "run: uv run python -m tonspur.gui.icon packaging/tonspur.ico docs/icon.png"
    assert ICO_FILE.read_bytes() == ico_bytes(), hint
    shown = QImage(str(PNG_FILE)).convertToFormat(QImage.Format.Format_ARGB32)
    assert shown == icon_image(256), hint


def test_icon_command_writes_both_files(qapp: QApplication, tmp_path: Path) -> None:
    ico, png = tmp_path / "Ä.ico", tmp_path / "Ä.png"

    assert icon.main([str(ico), str(png)]) == 0

    assert ico.read_bytes() == ico_bytes()
    assert QImage(str(png)).size() == QSize(256, 256)
    assert icon.main([]) == 2
