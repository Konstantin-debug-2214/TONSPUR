"""Render the main window to PNG files, to compare with the mockups in docs/design/.

    uv run python tests/gui/screenshots.py docs/screenshots

The scale comes from QT_SCALE_FACTOR (1 or 1.5) and ends up in the file names. The
window shows generated demo files; the online search is faked, nothing is sent.
Prints a JSON report with the size and the layout problems of every picture.
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from support import FakeLookup, layout_problems, wait_until  # noqa: E402

from tonspur.core import lookup  # noqa: E402
from tonspur.core.ffmpeg import find_binary  # noqa: E402
from tonspur.core.formats import AudioFormat  # noqa: E402
from tonspur.core.jobs import JobState  # noqa: E402
from tonspur.gui.app import prepare  # noqa: E402
from tonspur.gui.session import LookupState, Session  # noqa: E402
from tonspur.gui.window import MainWindow  # noqa: E402

DEMO_FILES = ("Strassenlicht.mp3", "Blaue_Stunde.wav", "Nachtfahrt.wav")
DEMO_DURATION = 232  # 03:52, as in the mockup


def demo_cover() -> bytes:
    """A stand-in album cover: a sun setting over lines of water."""
    image = QImage(600, 600, QImage.Format.Format_RGB32)
    image.fill(QColor("#232F5C"))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#F2540C"))
    painter.drawEllipse(QPointF(300, 360), 100, 100)
    painter.setBrush(QColor("#1B2447"))
    painter.drawRect(QRectF(0, 360, 600, 240))
    painter.setBrush(QColor("#34427A"))
    for y in range(372, 600, 22):
        painter.drawRect(QRectF(0, y, 600, 6))
    painter.end()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data().data())


def make_demo_media(folder: Path) -> list[Path]:
    paths = []
    for name in DEMO_FILES:
        target = folder / name
        title = target.stem.replace("_", " ")
        command = [str(find_binary("ffmpeg")), "-hide_banner", "-loglevel", "error", "-y"]
        command += ["-f", "lavfi", "-i", f"sine=frequency=220:duration={DEMO_DURATION}"]
        command += ["-ar", "8000", "-ac", "2"]
        command += ["-metadata", f"title={title}", "-metadata", "artist=Stadtlicht", str(target)]
        subprocess.run(command, check=True, stdin=subprocess.DEVNULL, capture_output=True)
        paths.append(target)
    return paths


def render(out_dir: Path) -> dict[str, dict[str, object]]:
    app = QApplication.instance() or QApplication(sys.argv)
    assert isinstance(app, QApplication)
    prepare(app)
    scale = app.devicePixelRatio()
    suffix = f"@{scale:g}x"
    out_dir.mkdir(parents=True, exist_ok=True)
    report: dict[str, dict[str, object]] = {}

    fake = FakeLookup(demo_cover())
    for name in DEMO_FILES:
        fake.add_recording("Stadtlicht", Path(name).stem.replace("_", " "), "Blaue Stunde", "2011")
    lookup._default_service = fake.service
    os.environ.pop(lookup.ACOUSTID_KEY_ENV, None)  # text search only, no fpcalc

    with tempfile.TemporaryDirectory(prefix="tonspur-screenshots-") as folder:
        window = MainWindow(Session(max_workers=2))
        window.show()
        session = window.session

        def shoot(name: str) -> None:
            app.processEvents()
            pixmap = window.grab()
            pixmap.save(str(out_dir / f"{name}{suffix}.png"))
            report[name] = {
                "file": f"{name}{suffix}.png",
                "pixels": [pixmap.width(), pixmap.height()],
                "logical": [window.width(), window.height()],
                "problems": layout_problems(window),
            }

        def searched(job_id: int) -> bool:
            return session.metadata(job_id).lookup in (LookupState.FOUND, LookupState.NOT_FOUND)

        shoot("leer")

        first, second, third = make_demo_media(Path(folder))
        # As in the mockup: the first file is done, two are still to be converted.
        (first_id,) = window.add_files([first])
        wait_until(lambda: searched(first_id))
        session.convert()
        wait_until(lambda: session.job(first_id).state is JobState.DONE)
        _, third_id = window.add_files([second, third])
        window.select(third_id)
        wait_until(lambda: all(searched(job.id) for job in session.jobs()))

        export = window.export_tab
        export.format_buttons[AudioFormat.M4A].click()
        export.normalize_switch.click()
        shoot("export")

        window.tab_bar.setCurrentIndex(1)
        shoot("metadaten")

        window.tab_bar.setCurrentIndex(0)
        export.format_buttons[AudioFormat.WAV].click()
        export.tempo_dial.setTempo(1.26)
        shoot("export-wav-tempo")

        window.tab_bar.setCurrentIndex(1)
        fake.offline = True
        session.search_again(third_id)
        wait_until(lambda: session.metadata(third_id).lookup is LookupState.UNAVAILABLE)
        shoot("metadaten-wav-offline")

        window.tab_bar.setCurrentIndex(0)
        window.info_button.click()
        shoot("info")

        window.close()
    return report


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("docs/screenshots")
    print(json.dumps(render(target), ensure_ascii=True, indent=1))
