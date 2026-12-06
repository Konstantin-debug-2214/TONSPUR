"""Render the main window to PNG files, to compare with the mockups in docs/design/.

    $env:TONSPUR_LANG = "de"; uv run python tests/gui/screenshots.py docs/screenshots/de
    $env:TONSPUR_LANG = "en"; uv run python tests/gui/screenshots.py docs/screenshots/en

The language comes from TONSPUR_LANG (else the language of Windows), the scale from
QT_SCALE_FACTOR (1 or 1.5), which ends up in the file names. The window shows generated
demo files; the online search is faked, nothing is sent. Prints a JSON report with the
size and the problems of every picture: everything cut off or overlapping and, in a
translation, every text that is still German.
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QIODevice, QPoint, QPointF, QRect, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402
from support import (  # noqa: E402
    FakeLookup,
    FakeSink,
    drag,
    footer_problems,
    layout_problems,
    visible_texts,
    wait_until,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from i18n_catalog import untranslated  # noqa: E402
from tonspur.core import i18n, lookup  # noqa: E402
from tonspur.core.ffmpeg import find_binary  # noqa: E402
from tonspur.core.formats import AudioFormat  # noqa: E402
from tonspur.core.jobs import JobState  # noqa: E402
from tonspur.gui import player  # noqa: E402
from tonspur.gui.app import prepare  # noqa: E402
from tonspur.gui.session import LookupState, Session  # noqa: E402
from tonspur.gui.window import MainWindow  # noqa: E402

DEMO_FILES = ("Strassenlicht.mp3", "Blaue_Stunde.wav", "Nachtfahrt.wav")
DEMO_DURATION = 232  # 03:52, as in the mockup
# A tone that swells and fades, so the waveform has a shape.
DEMO_SIGNAL = "(0.3+0.2*sin(2*PI*t/47)+0.15*sin(2*PI*t/13)+0.1*sin(2*PI*t/5))*sin(2*PI*220*t)"
DEMO_TRIM = (41.0, 208.0)  # 00:41 and 03:28, as in the mockup
LONG_FOLDER = {
    "de": "Konvertiert für die lange Autofahrt am Wochenende",
    "en": "Converted for the long drive at the weekend",
}
"""A target folder with a long name, in the language of the window."""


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
        command += ["-f", "lavfi", "-i", f"aevalsrc={DEMO_SIGNAL}:s=8000:d={DEMO_DURATION}"]
        command += ["-ac", "2"]
        command += ["-metadata", f"title={title}", "-metadata", "artist=Stadtlicht", str(target)]
        subprocess.run(command, check=True, stdin=subprocess.DEVNULL, capture_output=True)
        paths.append(target)
    return paths


def render(out_dir: Path) -> dict[str, dict[str, object]]:
    app = QApplication.instance() or QApplication(sys.argv)
    assert isinstance(app, QApplication)
    prepare(app)
    language = i18n.language()
    # The language is chosen; without the variable the settings field shows no hint on it.
    os.environ.pop(i18n.LANG_ENV, None)
    scale = app.devicePixelRatio()
    suffix = f"@{scale:g}x"
    out_dir.mkdir(parents=True, exist_ok=True)
    report: dict[str, dict[str, object]] = {}

    fake = FakeLookup(demo_cover())
    for name in DEMO_FILES:
        fake.add_recording("Stadtlicht", Path(name).stem.replace("_", " "), "Blaue Stunde", "2011")
    lookup._default_service = fake.service
    os.environ.pop(lookup.ACOUSTID_KEY_ENV, None)  # text search only, no fpcalc
    # Nothing is heard: playback goes to a silent sink whose time passes on demand.
    sinks: list[FakeSink] = []
    player.create_sink = lambda audio_format: sinks.append(FakeSink(audio_format)) or sinks[-1]

    with tempfile.TemporaryDirectory(prefix="tonspur-screenshots-") as folder:
        window = MainWindow(Session(max_workers=2))
        window.settings_popup.set_choice(language)  # as if chosen in the settings
        window.show()
        session = window.session

        def shoot(name: str, popup: QWidget | None = None) -> None:
            """Save the window; a ``popup`` (a window of its own) is painted on top."""
            for _ in range(5):  # a list that grew takes a few rounds to settle
                app.processEvents()
            pixmap = window.grab()
            problems = layout_problems(window) + footer_problems(window)
            if popup is not None:
                corner = popup.pos() - window.mapToGlobal(QPoint(0, 0))
                inside = window.rect().contains(QRect(corner, popup.size()))
                problems = [] if inside else [f"popup reaches outside the window ({corner})"]
                painter = QPainter(pixmap)
                painter.drawPixmap(corner, popup.grab())
                painter.end()
            if language != i18n.SOURCE_LANGUAGE:
                texts = visible_texts(window)
                problems += [f"not translated: {text!r}" for text in untranslated(texts, language)]
            pixmap.save(str(out_dir / f"{name}{suffix}.png"))
            report[name] = {
                "file": f"{name}{suffix}.png",
                "language": language,
                "pixels": [pixmap.width(), pixmap.height()],
                "logical": [window.width(), window.height()],
                "problems": problems,
            }

        def searched(job_id: int) -> bool:
            return session.metadata(job_id).lookup in (LookupState.FOUND, LookupState.NOT_FOUND)

        shoot("leer")  # as on the first start: the online search is off

        window.online_switch.click()  # on, for the found tags and covers of the mockup
        first, second, third = make_demo_media(Path(folder))
        # As in the mockup: the first file is done, two are still to be converted.
        # It becomes a WAV, which cannot carry the cover that was found: a notice.
        (first_id,) = window.add_files([first])
        wait_until(lambda: searched(first_id))
        window.export_tab.format_buttons[AudioFormat.WAV].click()
        session.convert()
        wait_until(lambda: session.job(first_id).state is JobState.DONE)
        second_id, third_id = window.add_files([second, third])
        # Every row has its own target format.
        window.select(second_id)
        window.export_tab.format_buttons[AudioFormat.FLAC].click()
        window.select(third_id)
        wait_until(lambda: all(searched(job.id) for job in session.jobs()))
        wait_until(lambda: window.waveform.waveform() is not None)

        # Drag the two markers to where the mockup has them.
        waveform = window.waveform
        for index, seconds in enumerate(DEMO_TRIM):
            start = QPoint(waveform.marker_x(index), 60)
            drag(waveform, start, QPoint(round(waveform.x_at(seconds)), 60))

        export = window.export_tab
        export.format_buttons[AudioFormat.M4A].click()
        export.normalize_switch.click()
        shoot("export")

        window.tab_bar.setCurrentIndex(1)
        shoot("metadaten")

        window.tab_bar.setCurrentIndex(0)
        export.format_buttons[AudioFormat.WAV].click()
        export.tempo_dial.setTempo(1.26)
        waveform.seekRequested.emit(96.0)  # a click into the waveform: the position line
        shoot("export-wav-tempo")

        window.tab_bar.setCurrentIndex(1)
        fake.offline = True
        session.search_again(third_id)
        wait_until(lambda: session.metadata(third_id).lookup is LookupState.UNAVAILABLE)
        shoot("metadaten-wav-offline")

        # Off: nothing is searched, the status line points to the footer. The footer at
        # its widest, with a long target folder: nothing overlaps.
        window.online_switch.click()
        long_folder = Path(folder) / LONG_FOLDER.get(language, LONG_FOLDER["en"])
        long_folder.mkdir()
        window.set_target_folder(long_folder)
        shoot("metadaten-suche-aus")
        window.set_target_folder(None)
        window.online_switch.click()

        window.tab_bar.setCurrentIndex(0)
        window.settings_button.click()
        shoot("einstellungen")
        window.info_button.click()  # closes the settings field
        shoot("info")

        # While playing, with both markers at the edges: the line has just left the
        # first one, so the time at its foot stands where "00:00" would be.
        window.info_button.click()
        # The part between the markers as a row of its own, selected.
        clip_id = window.make_clip()
        assert clip_id is not None
        window.select(clip_id)
        shoot("ausschnitt")

        # The menu of a finished row with a notice, opened with a right click.
        assert session.job(first_id).notices
        rows = window.queue_panel.list.rows
        spot = rows.row_rect(0).center()
        window.queue_panel.show_context_menu(first_id, rows.mapToGlobal(spot))
        menu = window.queue_panel.menu
        assert menu is not None
        shoot("zeilenmenue", menu)
        menu.close()

        window.select(third_id)
        for index, x in enumerate((-40, waveform.width() + 40)):
            drag(waveform, QPoint(waveform.marker_x(index), 60), QPoint(x, 60))
        export.tempo_dial.reset()
        export.normalize_switch.click()  # off: the preview is rendered much faster
        window.restart_playback()
        wait_until(window.player.is_playing)
        sinks[-1].advance(4.0)
        wait_until(lambda: window.timeline.position_text() == "00:04")
        shoot("wiedergabe")

        window.close()
    return report


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("docs/screenshots")
    print(json.dumps(render(target), ensure_ascii=True, indent=1))
