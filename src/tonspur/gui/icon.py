"""The app icon: an accent-coloured tile with a white ring (docs/design.md).

It is drawn, not loaded: the window and the taskbar get it from app_icon(). The exe
and the installer need a file, which this module writes:

    uv run python -m tonspur.gui.icon packaging/tonspur.ico docs/icon.png
"""

import struct
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QImage, QPainter, QPen, QPixmap

from tonspur.gui import theme

ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)

_PNG_FROM = 256  # an .ico holds its largest picture as PNG, the small ones as bitmaps


def icon_image(size: int) -> QImage:
    """The icon as a picture of ``size`` pixels with transparent corners."""
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(theme.ACCENT))
    painter.drawRoundedRect(QRectF(0, 0, size, size), size * 0.22, size * 0.22)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    pen = QPen(QColor(theme.SURFACE), size * 0.11)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.drawEllipse(QPointF(size / 2, size / 2), size * 0.2, size * 0.2)
    painter.end()
    return image


def app_icon() -> QIcon:
    """The icon in all its sizes, for windows and the taskbar."""
    icon = QIcon()
    for size in ICON_SIZES:
        icon.addPixmap(QPixmap.fromImage(icon_image(size)))
    return icon


def png_bytes(size: int) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    # The stubs ask for bytes, Qt itself takes only a str here.
    icon_image(size).save(buffer, "PNG")  # type: ignore[call-overload]
    return bytes(buffer.data().data())


def _bitmap_bytes(size: int) -> bytes:
    """A 32-bit bitmap as an .ico stores it: rows from the bottom up, then the mask."""
    image = icon_image(size)
    header = struct.pack("<IiiHHIIiiII", 40, size, 2 * size, 1, 32, 0, 0, 0, 0, 0, 0)
    rows = bytearray()
    for y in reversed(range(size)):
        for x in range(size):
            pixel = image.pixel(x, y)  # 0xAARRGGBB, written little-endian: B, G, R, A
            rows += struct.pack("<I", pixel)
    mask_row = bytes(((size + 31) // 32) * 4)  # all visible; the alpha channel decides
    return header + bytes(rows) + mask_row * size


def ico_bytes() -> bytes:
    """The icon as the content of an .ico file with all ICON_SIZES."""
    pictures = [
        png_bytes(size) if size >= _PNG_FROM else _bitmap_bytes(size) for size in ICON_SIZES
    ]
    offset = 6 + 16 * len(pictures)
    directory = struct.pack("<HHH", 0, 1, len(pictures))
    for size, picture in zip(ICON_SIZES, pictures, strict=True):
        edge = size % 256  # 0 stands for 256
        directory += struct.pack("<BBBBHHII", edge, edge, 0, 0, 1, 32, len(picture), offset)
        offset += len(picture)
    return directory + b"".join(pictures)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print("usage: python -m tonspur.gui.icon <target.ico> <target.png>", file=sys.stderr)
        return 2
    app = QGuiApplication.instance() or QGuiApplication([])
    Path(args[0]).write_bytes(ico_bytes())
    Path(args[1]).write_bytes(png_bytes(ICON_SIZES[-1]))
    del app
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
