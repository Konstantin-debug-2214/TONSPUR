"""The main window: layout, the self-drawn controls and the link to the job queue."""

import json
import math
import os
import re
import subprocess
import sys
import threading
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QFontInfo, QMouseEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from support import FakeLookup, drag, layout_problems, wait_until

from tonspur.core import i18n
from tonspur.core.formats import AudioFormat
from tonspur.core.jobs import ExportSettings, JobSnapshot, JobState, QueuePhase, QueueStatus
from tonspur.core.lookup import UNAVAILABLE_NOTICE
from tonspur.core.metadata import Tags, read_tags
from tonspur.gui import app, theme
from tonspur.gui.export_tab import LOSSLESS_HINT, ORIGINAL_TEMPO_NOTE
from tonspur.gui.metadata_tab import STATUS_TEXTS, WAV_HINT
from tonspur.gui.session import ExportOptions, LookupState, Session
from tonspur.gui.settings import load_options, save_options
from tonspur.gui.theme import Text
from tonspur.gui.widgets import TempoDial
from tonspur.gui.window import MainWindow

DESIGN = Path(__file__).resolve().parents[2] / "docs" / "design.md"
CLIENT_HEIGHT = theme.MIN_HEIGHT - theme.TITLE_BAR_HEIGHT


def click(widget: QWidget, position: QPoint | None = None) -> None:
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=position or widget.rect().center())
    QApplication.processEvents()


def settle() -> None:
    """Let Qt finish laying out, which can take more than one round of events."""
    for _ in range(3):
        QApplication.processEvents()


def snapshot(job_id: int, name: str, state: JobState = JobState.READY) -> JobSnapshot:
    return JobSnapshot(
        id=job_id,
        source=Path(name),
        settings=ExportSettings(AudioFormat.MP3),
        state=state,
        progress=0.0,
        info=None,
        output=None,
        error="kaputt" if state is JobState.FAILED else None,
    )


# --- Theme -------------------------------------------------------------------


def test_theme_has_every_colour_token_of_the_design() -> None:
    rows = re.findall(r"^\| `(\w+)` \| `(#[0-9A-Fa-f]{6})` \|", DESIGN.read_text("utf-8"), re.M)

    assert len(rows) == 12
    for token, value in rows:
        assert getattr(theme, token.upper()) == value, token


def test_bundled_fonts_are_loaded(qapp: QApplication) -> None:
    assert (theme.FONT_DIR / "OFL.txt").read_text("utf-8").startswith("Copyright © 2017 IBM")
    assert QFontInfo(theme.font(Text.BODY)).family() == "IBM Plex Sans"
    assert QFontInfo(theme.font(Text.HEADING)).family() == "IBM Plex Mono"
    assert QFontInfo(theme.font(Text.WORDMARK)).bold()
    assert theme.font(Text.HEADING).letterSpacing() == 112  # 0.12 em


def test_no_inline_styles_in_widgets() -> None:
    # Colours and style sheets belong into theme.py alone.
    gui = Path(theme.__file__).parent
    for module in gui.glob("*.py"):
        if module.name == "theme.py":
            continue
        source = module.read_text("utf-8")
        assert "setStyleSheet(" not in source.replace("setStyleSheet(theme.", ""), module.name
        assert not re.search(r"#[0-9A-Fa-f]{6}\b", source), module.name


# --- Window ------------------------------------------------------------------


def test_empty_window_fits_the_minimum_size(window: MainWindow) -> None:
    assert window.windowTitle() == "Tonspur"
    assert (window.minimumWidth(), window.minimumHeight()) == (1200, CLIENT_HEIGHT)
    assert (window.width(), window.height()) == (1200, CLIENT_HEIGHT)
    assert layout_problems(window) == []

    assert (window.wordmark.text(), window.model.text()) == ("TONSPUR", "TS · 1")
    assert window.local_note.text() == "LOKALE VERARBEITUNG · KEIN UPLOAD"
    assert window.online_label.text() == "ONLINE-SUCHE"
    assert window.main_button.text() == "0 Dateien konvertieren"
    assert not window.main_button.isEnabled()
    assert window.queue_panel.heading.count.text() == "0"
    assert window.queue_panel.heading.status.text() == "BEREIT"
    assert window.queue_panel.add_button.text() == "+ Dateien hinzufügen"
    assert window.file_header.name.fullText() == "Keine Datei gewählt"
    assert not window.file_header.play_button.isEnabled()


def test_fixed_measures_of_the_design(window: MainWindow) -> None:
    def top(widget: QWidget) -> int:
        return widget.mapTo(window, QPoint(0, 0)).y()

    assert window.waveform.height() == 136
    assert window.queue_panel.width() == 248
    assert window.file_header.height() == window.queue_panel.heading.height() == 34
    # The waveform box starts level with the queue box.
    assert top(window.waveform) == top(window.queue_panel.list)
    assert window.queue_panel.x() == 28
    assert window.waveform.mapTo(window, QPoint(0, 0)).x() == 28 + 248 + 28
    assert window.info_button.size().width() == 30
    assert window.main_button.mapTo(window, QPoint(0, 0)).x() + window.main_button.width() == 1172


def test_additional_width_goes_to_the_right_column(window: MainWindow, qapp: QApplication) -> None:
    before = window.waveform.width()

    window.resize(1500, 800)
    qapp.processEvents()

    assert window.queue_panel.width() == 248
    assert window.waveform.width() == before + 300
    assert window.waveform.height() == 136
    assert layout_problems(window) == []


def test_gui_version_flag_prints_the_version_of_the_info_field(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def no_window(*args: object) -> None:
        raise AssertionError("--version must not open a window")

    monkeypatch.setattr(sys, "argv", ["tonspur-gui", "--version"])
    monkeypatch.setattr(app, "MainWindow", no_window)

    assert app.main() == 0
    assert capsys.readouterr().out == f"tonspur-gui {version('tonspur')}\n"


def test_gui_version_flag_without_stdout_shows_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    # Started without a console and without redirection, a windowed program has no stdout.
    monkeypatch.setattr(sys, "argv", ["tonspur-gui", "--version"])
    monkeypatch.setattr(sys, "stdout", None)

    assert app.main() == 0


def test_info_button_shows_model_and_version(window: MainWindow) -> None:
    assert not window.info_popup.isVisible()

    click(window.info_button)

    assert window.info_popup.isVisible() and window.info_button.isChecked()
    assert window.info_popup.title.text() == "TONSPUR TS · 1"
    assert window.info_popup.version.text() == f"Version {version('tonspur')}"
    assert layout_problems(window) == []

    click(window.waveform)  # a click anywhere else closes it

    assert not window.info_popup.isVisible() and not window.info_button.isChecked()

    click(window.info_button)
    click(window.info_button)
    assert not window.info_popup.isVisible()


# --- Tabs --------------------------------------------------------------------


def test_tabs_switch_without_moving_anything(window: MainWindow) -> None:
    bar = window.tab_bar
    assert window.tabs.currentWidget() is window.export_tab
    height, bottom = window.tabs.height(), window.main_button.geometry()

    click(bar, bar.tab_rect(1).center())

    assert bar.currentIndex() == 1
    assert window.tabs.currentWidget() is window.metadata_tab
    assert (window.tabs.height(), window.main_button.geometry()) == (height, bottom)
    assert layout_problems(window) == []

    click(bar, bar.tab_rect(0).center())

    assert window.tabs.currentWidget() is window.export_tab


# --- Export tab --------------------------------------------------------------


def test_format_pills_with_separator_between_lossy_and_lossless(window: MainWindow) -> None:
    tab = window.export_tab
    lefts = {fmt: button.x() for fmt, button in tab.format_buttons.items()}

    assert [button.text() for button in tab.format_buttons.values()] == [
        "MP3", "M4A", "OGG", "WAV", "FLAC",
    ]  # fmt: skip
    assert lefts[AudioFormat.OGG] < tab.format_separator.x() < lefts[AudioFormat.WAV]
    assert tab.format_buttons[AudioFormat.MP3].isChecked()

    click(tab.format_buttons[AudioFormat.OGG])

    assert [fmt for fmt, button in tab.format_buttons.items() if button.isChecked()] == [
        AudioFormat.OGG
    ]
    assert window.session.options.format is AudioFormat.OGG
    # Checking a pill makes its text bold, but nothing moves.
    assert {fmt: button.x() for fmt, button in tab.format_buttons.items()} == lefts


@pytest.mark.parametrize("lossless", [AudioFormat.WAV, AudioFormat.FLAC])
def test_lossless_formats_lock_the_quality(window: MainWindow, lossless: AudioFormat) -> None:
    tab = window.export_tab
    places = [button.geometry() for button in tab.quality_buttons.values()]
    assert not tab.lossless_hint.isVisible()
    assert all(button.isEnabled() for button in tab.quality_buttons.values())

    click(tab.format_buttons[lossless])

    assert not any(button.isEnabled() for button in tab.quality_buttons.values())
    assert tab.lossless_hint.isVisible()
    assert tab.lossless_hint.text() == LOSSLESS_HINT == "verlustfrei, kein Regler nötig"
    assert theme.DISABLED_OPACITY == 0.4
    assert [button.geometry() for button in tab.quality_buttons.values()] == places
    assert layout_problems(window) == []

    click(tab.quality_buttons[128])  # locked: nothing happens
    assert window.session.options.quality == 320

    click(tab.format_buttons[AudioFormat.MP3])

    assert all(button.isEnabled() for button in tab.quality_buttons.values())
    assert not tab.lossless_hint.isVisible()


def test_quality_buttons(window: MainWindow) -> None:
    tab = window.export_tab
    assert list(tab.quality_buttons) == [128, 192, 320]
    assert all(button.width() == button.height() == 54 for button in tab.quality_buttons.values())
    assert tab.quality_buttons[320].isChecked()

    click(tab.quality_buttons[192])

    assert [level for level, button in tab.quality_buttons.items() if button.isChecked()] == [192]
    assert window.session.options.quality == 192


def test_normalize_switch(window: MainWindow) -> None:
    switch = window.export_tab.normalize_switch
    assert not switch.isChecked() and not window.session.options.normalize

    click(switch)
    assert switch.isChecked() and window.session.options.normalize

    click(switch)
    assert not window.session.options.normalize


# --- Remembered export settings ----------------------------------------------


def ini_settings(tmp_path: Path) -> QSettings:
    return QSettings(str(tmp_path / "tonspur.ini"), QSettings.Format.IniFormat)


def test_first_start_uses_mp3_at_320(tmp_path: Path) -> None:
    assert load_options(ini_settings(tmp_path)) == ExportOptions(
        format=AudioFormat.MP3, quality=320, normalize=False, tempo=1.0, remove_vocals=False
    )


def test_export_settings_are_restored_at_the_next_start(
    qapp: QApplication, fake_lookup: FakeLookup, tmp_path: Path
) -> None:
    first = MainWindow(Session(max_workers=1), settings=ini_settings(tmp_path))
    first.show()
    tab = first.export_tab
    assert tab.options() == ExportOptions()

    click(tab.format_buttons[AudioFormat.WAV])
    click(tab.format_buttons[AudioFormat.OGG])
    click(tab.quality_buttons[192])
    click(tab.normalize_switch)
    click(tab.vocals_switch)
    tab.tempo_dial.setTempo(0.84)
    first.close()

    second = MainWindow(Session(max_workers=1), settings=ini_settings(tmp_path))
    second.show()
    qapp.processEvents()
    expected = ExportOptions(
        format=AudioFormat.OGG, quality=192, normalize=True, tempo=0.84, remove_vocals=True
    )
    tab = second.export_tab

    assert second.session.options == tab.options() == expected
    assert tab.format_buttons[AudioFormat.OGG].isChecked()
    assert tab.quality_buttons[192].isChecked()
    assert tab.normalize_switch.isChecked() and tab.vocals_switch.isChecked()
    assert tab.tempo_dial.tempo() == 0.84 and tab.tempo_value.text() == "0,84×"
    second.close()


def test_remembered_wav_shows_its_hints_right_away(
    qapp: QApplication, fake_lookup: FakeLookup, tmp_path: Path
) -> None:
    save_options(ini_settings(tmp_path), ExportOptions(format=AudioFormat.WAV, quality=128))

    window = MainWindow(Session(max_workers=1), settings=ini_settings(tmp_path))
    window.show()
    qapp.processEvents()

    assert window.export_tab.lossless_hint.isVisible()
    window.tab_bar.setCurrentIndex(1)
    qapp.processEvents()
    assert window.metadata_tab.wav_hint.isVisible()
    window.close()


def test_unusable_stored_settings_fall_back_to_the_defaults(tmp_path: Path) -> None:
    settings = ini_settings(tmp_path)
    settings.setValue("export/format", "aiff")
    settings.setValue("export/quality", "256")
    settings.setValue("export/tempo", "schnell")
    settings.setValue("export/normalize", "vielleicht")

    assert load_options(settings) == ExportOptions()

    settings.setValue("export/tempo", 7.5)
    settings.setValue("export/quality", "viel")
    assert load_options(settings) == ExportOptions()


def test_window_without_settings_stores_nothing(window: MainWindow) -> None:
    # The fixture's window gets no settings, so tests never touch the user's.
    click(window.export_tab.format_buttons[AudioFormat.FLAC])

    assert window.session.options.format is AudioFormat.FLAC


def test_vocal_removal_switch(window: MainWindow) -> None:
    tab = window.export_tab
    switch = tab.vocals_switch
    below = (
        switch.mapTo(window, QPoint(0, 0)).y()
        - tab.normalize_switch.mapTo(window, QPoint(0, 0)).y()
    )
    assert not switch.isChecked() and not window.session.options.remove_vocals
    assert below > tab.normalize_switch.height(), "below the normalisation switch"
    assert switch.x() == tab.normalize_switch.x()
    assert not tab.vocals_hint.isVisible()

    click(switch)

    assert switch.isChecked() and window.session.options.remove_vocals
    assert not tab.vocals_hint.isVisible(), "no file, no hint"
    assert layout_problems(window) == []

    click(switch)
    assert not window.session.options.remove_vocals


@pytest.mark.parametrize(
    ("channels", "hint"), [(1, "Mono: nicht möglich"), (6, "Kein Stereo: nicht möglich")]
)
def test_vocal_removal_hint_for_files_that_are_not_stereo(
    window: MainWindow, channels: int, hint: str
) -> None:
    tab = window.export_tab
    place = tab.tempo_dial.mapTo(window, QPoint(0, 0))

    tab.set_source_channels(channels)
    assert not tab.vocals_hint.isVisible(), "only while the switch is on"

    click(tab.vocals_switch)

    assert tab.vocals_hint.isVisible() and tab.vocals_hint.text() == hint
    assert tab.tempo_dial.mapTo(window, QPoint(0, 0)) == place, "nothing moves"
    assert layout_problems(window) == []

    tab.set_source_channels(2)
    assert not tab.vocals_hint.isVisible()
    tab.set_source_channels(channels)
    assert tab.vocals_hint.isVisible()
    tab.set_source_channels(None)
    assert not tab.vocals_hint.isVisible()


# --- Tempo dial --------------------------------------------------------------


def test_dial_scale_is_logarithmic(qapp: QApplication) -> None:
    dial = TempoDial()

    assert (dial.tempo(), dial.angle()) == (1.0, 0.0)
    for position, tempo in [(-1.0, 0.5), (-0.5, 0.71), (0.5, 1.41), (1.0, 2.0)]:
        dial.setPosition(position)
        assert dial.tempo() == tempo
        # Half and double speed are equally far from the centre.
        assert dial.angle() == pytest.approx(position * 135, abs=1.5)

    dial.setTempo(5.0)
    assert dial.tempo() == 2.0
    dial.setTempo(0.1)
    assert dial.tempo() == 0.5


def test_dial_snaps_in_at_original_tempo(qapp: QApplication) -> None:
    dial = TempoDial()
    for position in (0.05, -0.05, 0.0):
        dial.setPosition(position)
        assert dial.tempo() == 1.0

    dial.setPosition(0.07)
    assert dial.tempo() == 1.05


def test_dial_is_dragged_vertically(window: MainWindow) -> None:
    dial = window.export_tab.tempo_dial
    centre = dial.rect().center()
    changes: list[float] = []
    dial.tempoChanged.connect(changes.append)

    drag(dial, centre, centre - QPoint(0, 4))  # stays in the detent
    assert dial.tempo() == 1.0 and changes == []

    drag(dial, centre, centre - QPoint(0, TempoDial.DRAG_PIXELS // 2))
    assert dial.tempo() == pytest.approx(math.sqrt(2), abs=0.01)
    assert changes == sorted(changes) and changes[-1] == dial.tempo()
    assert window.session.options.tempo == dial.tempo()

    drag(dial, centre, centre + QPoint(0, 400))  # far down: the slow end
    assert dial.tempo() == 0.5

    drag(dial, centre, centre - QPoint(0, TempoDial.DRAG_PIXELS))  # back to the centre
    assert dial.tempo() == 1.0, "dragging through the centre snaps in"


def test_dial_is_dragged_horizontally(window: MainWindow) -> None:
    dial = window.export_tab.tempo_dial
    edge = QPoint(8, 8)  # away from the centre, which is a button of its own

    drag(dial, edge, edge + QPoint(TempoDial.DRAG_PIXELS // 2, 0))
    assert dial.tempo() == pytest.approx(math.sqrt(2), abs=0.01), "to the right is faster"
    assert window.session.options.tempo == dial.tempo()

    drag(dial, edge, edge - QPoint(TempoDial.DRAG_PIXELS, 0))
    assert dial.tempo() == pytest.approx(1 / math.sqrt(2), abs=0.01), "to the left is slower"

    drag(dial, edge, edge - QPoint(400, 0))
    assert dial.tempo() == 0.5

    # Right and up add up, right and down cancel each other.
    dial.reset()
    quarter = TempoDial.DRAG_PIXELS // 4
    drag(dial, edge, edge + QPoint(quarter, -quarter))
    assert dial.tempo() == pytest.approx(math.sqrt(2), abs=0.02)
    dial.reset()
    drag(dial, edge, edge + QPoint(40, 40))
    assert dial.tempo() == 1.0


def test_dial_centre_is_accent_and_resets_on_a_click(window: MainWindow) -> None:
    tab = window.export_tab
    dial = tab.tempo_dial
    centre = dial.centre().toPoint()

    def centre_colour() -> str:
        return dial.grab().toImage().pixelColor(centre).name().upper()

    assert centre_colour() == theme.ACCENT, "also at the original tempo"
    dial.setTempo(1.5)
    assert centre_colour() == theme.ACCENT
    assert dial.grab().toImage().pixelColor(centre + QPoint(0, 14)).name().upper() == theme.SURFACE

    click(dial, centre)

    assert dial.tempo() == 1.0 and window.session.options.tempo == 1.0
    assert tab.tempo_value.text() == "1,00×"

    # Anywhere else a click changes nothing.
    dial.setTempo(1.5)
    click(dial, QPoint(8, 8))
    click(dial, centre + QPoint(0, 16))
    assert dial.tempo() == 1.5

    # A drag that begins on the centre is a drag, not a click.
    drag(dial, centre, centre + QPoint(30, 0))
    assert dial.tempo() > 1.5

    # Pressed on the centre, released elsewhere after a tiny slip: nothing.
    dial.setTempo(1.5)
    QTest.mousePress(dial, Qt.MouseButton.LeftButton, pos=centre)
    QTest.mouseRelease(dial, Qt.MouseButton.LeftButton, pos=centre + QPoint(2, 1))
    assert dial.tempo() == 1.0, "a click may slip by a pixel or two"


def test_dial_shows_a_hand_over_its_centre(window: MainWindow) -> None:
    dial = window.export_tab.tempo_dial

    def hover(point: QPoint) -> Qt.CursorShape:
        move = QMouseEvent(
            QEvent.Type.MouseMove,
            QPointF(point),
            QPointF(dial.mapToGlobal(point)),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(dial, move)
        return dial.cursor().shape()

    assert hover(dial.centre().toPoint()) is Qt.CursorShape.PointingHandCursor
    assert hover(QPoint(6, 6)) is Qt.CursorShape.SizeAllCursor
    assert hover(dial.centre().toPoint() + QPoint(4, 3)) is Qt.CursorShape.PointingHandCursor
    assert dial.tempo() == 1.0, "hovering changes nothing"


def test_dial_double_click_wheel_and_keys(window: MainWindow) -> None:
    dial = window.export_tab.tempo_dial
    dial.setTempo(1.5)

    QTest.mouseDClick(dial, Qt.MouseButton.LeftButton, pos=QPoint(8, 8))
    assert dial.tempo() == 1.0

    centre = QPointF(dial.rect().center())
    wheel = QWheelEvent(
        centre,
        dial.mapToGlobal(centre),
        QPoint(0, 0),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(dial, wheel)
    assert dial.tempo() == 1.01

    QTest.keyClick(dial, Qt.Key.Key_Up)
    assert dial.tempo() == 1.02
    QTest.keyClick(dial, Qt.Key.Key_Down)
    QTest.keyClick(dial, Qt.Key.Key_Left)
    assert dial.tempo() == 1.0


def test_tempo_readout(window: MainWindow) -> None:
    tab = window.export_tab
    dial_place = tab.tempo_dial.mapTo(window, QPoint(0, 0))

    assert tab.tempo_value.text() == "1,00×"
    assert tab.tempo_value.property("tone") == "ink"
    assert tab.tempo_note.text() == ORIGINAL_TEMPO_NOTE == "Originaltempo\nMitte setzt zurück"

    for tempo, value, note in [
        (2.0, "2,00×", "Tonhöhe +12,0 Halbtöne"),
        (0.5, "0,50×", "Tonhöhe −12,0 Halbtöne"),
        (1.26, "1,26×", "Tonhöhe +4,0 Halbtöne"),
    ]:
        tab.tempo_dial.setTempo(tempo)
        assert (tab.tempo_value.text(), tab.tempo_note.text()) == (value, note)
        assert tab.tempo_value.property("tone") == "accent"
        # The readout has a fixed width, so the dial stays where it is.
        assert tab.tempo_dial.mapTo(window, QPoint(0, 0)) == dial_place
        assert layout_problems(window) == []

    tab.tempo_dial.reset()
    assert tab.tempo_value.property("tone") == "ink"
    # Two lines on purpose, and both fit.
    note = tab.tempo_note
    assert note.text().splitlines() == ["Originaltempo", "Mitte setzt zurück"]
    assert all(
        note.fontMetrics().horizontalAdvance(line) <= note.width()
        for line in note.text().splitlines()
    )
    assert note.heightForWidth(note.width()) <= note.height()


# --- Queue: display ----------------------------------------------------------


@pytest.mark.parametrize(
    ("phase", "text", "dot", "pulsing"),
    [
        (QueuePhase.READY, "BEREIT", theme.OK, False),
        (QueuePhase.ANALYZING, "ANALYSIERE…", theme.ACCENT, True),
        (QueuePhase.CONVERTING, "KONVERTIERE 2 VON 3", theme.ACCENT, True),
        (QueuePhase.DONE, "FERTIG", theme.OK, False),
        (QueuePhase.ERROR, "1 FEHLER", theme.ERROR, False),
    ],
)
def test_status_pill_shows_every_state_as_text(
    window: MainWindow, phase: QueuePhase, text: str, dot: str, pulsing: bool
) -> None:
    status = QueueStatus(phase=phase, total=3, finished=1, running=1, failed=1, fraction=0.4)
    heading = window.queue_panel.heading

    window.queue_panel.set_status(status)
    QApplication.processEvents()

    pill = heading.status
    assert pill.text() == status.label == text
    assert (pill.dotColor(), pill.isPulsing()) == (dot, pulsing)
    assert pill.isVisible() and heading.count.isVisible()
    assert pill.width() >= pill.sizeHint().width(), "the text is never cut off"
    assert layout_problems(window) == []


def test_rows_show_number_name_and_status(window: MainWindow) -> None:
    jobs = [
        snapshot(1, "Strassenlicht.mp3", JobState.DONE),
        snapshot(2, "Blaue_Stunde.wav"),
        snapshot(3, "Nachtfahrt.wav"),
        snapshot(4, "Kaputt.mp3", JobState.FAILED),
    ]

    window.queue_panel.set_jobs(jobs, selected=3)
    settle()

    rows = window.queue_panel.list.rows
    assert [rows.status_text(index) for index in range(4)] == [
        "fertig", "wartet", "gewählt", "Fehler",
    ]  # fmt: skip
    assert rows.row_rect(0).height() == 46
    assert window.queue_panel.heading.count.text() == "4"
    assert window.queue_panel.list.height() == 4 * 46 + 2
    assert layout_problems(window) == []


def test_long_queue_scrolls_inside_and_the_window_stays(window: MainWindow) -> None:
    size = window.size()
    jobs = [snapshot(number, f"Lied {number:02d} mit langem Namen.flac") for number in range(1, 31)]

    window.queue_panel.set_jobs(jobs, selected=1)
    QApplication.processEvents()

    queue = window.queue_panel.list
    assert window.size() == size
    assert queue.scroll_area.verticalScrollBar().isVisible(), "the list scrolls internally"
    assert queue.rows.height() == 30 * 46 > queue.height()
    button = window.queue_panel.add_button
    bottom = button.mapTo(window, QPoint(0, button.height())).y()
    assert bottom <= window.height() - theme.FOOTER_HEIGHT, "the add button stays visible"
    other = [problem for problem in layout_problems(window) if "scroll bar" not in problem]
    assert other == []


# --- Queue: bound to the job queue -------------------------------------------


def loaded(window: MainWindow) -> bool:
    done = (LookupState.FOUND, LookupState.NOT_FOUND, LookupState.UNAVAILABLE)
    jobs = window.session.jobs()
    return bool(jobs) and all(window.session.metadata(job.id).lookup in done for job in jobs)


@pytest.mark.ffmpeg
def test_files_are_analysed_searched_and_converted(
    window: MainWindow, fake_lookup: FakeLookup, make_audio: Callable[..., Path]
) -> None:
    sources = [
        make_audio("Strassenlicht.mp3", duration=1),
        make_audio("Blaue_Stunde.wav", duration=1),
        make_audio(
            "Nachtfahrt.wav", duration=3, tags={"artist": "stadtlicht", "title": "nachtfahrt"}
        ),
    ]
    labels: list[str] = []
    threads: set[threading.Thread] = set()
    window.session.statusChanged.connect(lambda status: labels.append(status.label))
    window.session.jobChanged.connect(lambda job: threads.add(threading.current_thread()))

    ids = window.add_files(sources)
    assert window.queue_panel.heading.status.text() == "ANALYSIERE…"
    wait_until(lambda: loaded(window))

    assert window.queue_panel.heading.count.text() == "3"
    assert window.queue_panel.heading.status.text() == "BEREIT"
    assert window.main_button.text() == "3 Dateien konvertieren" and window.main_button.isEnabled()
    assert window.selected_job() == ids[0]
    assert window.file_header.name.fullText() == "Strassenlicht.mp3"
    assert window.file_header.play_button.isEnabled()
    assert threads == {threading.main_thread()}, (
        "queue callbacks arrive as signals in the GUI thread"
    )

    # Selecting a row shows that file; the search ran by itself after adding.
    rows = window.queue_panel.list.rows
    click(rows, rows.row_rect(2).center())
    assert window.selected_job() == ids[2]
    assert rows.status_text(2) == "gewählt"
    assert (window.file_header.name.fullText(), window.file_header.duration.text()) == (
        "Nachtfahrt.wav",
        "00:03",
    )
    assert (window.timeline.start_text(), window.timeline.end_text()) == ("00:00", "00:03")
    window.tab_bar.setCurrentIndex(1)
    tab = window.metadata_tab
    assert tab.tags() == Tags(
        artist="Stadtlicht", title="Nachtfahrt", album="Blaue Stunde", year="2011"
    )
    assert tab.status.label.text() == "automatisch gefunden über MusicBrainz"
    assert tab.status.label.property("tone") == "ok"
    assert fake_lookup.searches() == 3
    assert layout_problems(window) == []

    QTest.keyClicks(tab.fields["album"], " (Remaster)")
    click(window.export_tab.format_buttons[AudioFormat.FLAC])
    click(window.export_tab.apply_button)
    click(window.main_button)
    # Wait for what the window shows: the last signals arrive after the last job.
    wait_until(lambda: window.queue_panel.heading.status.text() == "FERTIG")

    jobs = window.session.jobs()
    assert [job.state for job in jobs] == [JobState.DONE] * 3
    assert "KONVERTIERE 1 VON 3" in labels and labels[-1] == "FERTIG"
    assert window.queue_panel.heading.status.text() == "FERTIG"
    assert [rows.status_text(index) for index in range(3)] == ["fertig", "fertig", "gewählt"]
    assert window.main_button.text() == "0 Dateien konvertieren"
    assert not window.main_button.isEnabled()
    outputs = [job.output for job in jobs]
    assert all(output is not None and output.suffix == ".flac" for output in outputs)
    assert outputs[2] is not None
    assert read_tags(outputs[2]) == Tags(
        artist="Stadtlicht", title="Nachtfahrt", album="Blaue Stunde (Remaster)", year="2011"
    )


@pytest.mark.ffmpeg
def test_offline_keeps_source_tags_and_search_again_recovers(
    window: MainWindow, fake_lookup: FakeLookup, make_audio: Callable[..., Path]
) -> None:
    fake_lookup.offline = True
    source = make_audio(
        "Lied.mp3", duration=1, tags={"artist": "stadtlicht", "title": "Nachtfahrt"}
    )

    (job_id,) = window.add_files([source])
    wait_until(lambda: loaded(window))
    window.tab_bar.setCurrentIndex(1)
    QApplication.processEvents()

    tab = window.metadata_tab
    assert tab.status.label.text() == (
        "MusicBrainz nicht erreichbar, Metadaten aus der Quelldatei übernommen"
    )
    assert UNAVAILABLE_NOTICE.startswith(tab.status.label.text())
    # The notice is flush left with the fields above it.
    field_left = tab.fields["album"].mapTo(window, QPoint(0, 0)).x()
    assert tab.status.label.mapTo(window, QPoint(0, 0)).x() == field_left
    assert tab.tags() == Tags(artist="stadtlicht", title="Nachtfahrt", album="", year="")
    assert window.queue_panel.heading.status.text() == "BEREIT", "the queue status is untouched"
    assert layout_problems(window) == []

    fake_lookup.offline = False
    searches = fake_lookup.searches()
    # Without processing events in between, the result cannot have arrived yet.
    window.session.search_again(job_id)
    assert window.session.metadata(job_id).lookup is LookupState.SEARCHING
    assert tab.status.label.text() == STATUS_TEXTS[LookupState.SEARCHING]
    assert not tab.search_button.isEnabled()
    wait_until(lambda: loaded(window))
    click(tab.search_button)
    wait_until(lambda: loaded(window) and fake_lookup.searches() == searches + 2)

    assert tab.status.label.text() == "automatisch gefunden über MusicBrainz"
    assert tab.tags().album == "Blaue Stunde"
    assert tab.cover_details.fullText() == "" and not tab.cover.has_cover(), (
        "fake cover is no image"
    )


@pytest.mark.ffmpeg
def test_cover_of_the_source_and_wav_hint(
    window: MainWindow, make_audio: Callable[..., Path], make_image: Callable[..., Path]
) -> None:
    source = make_audio("Unbekannt.mp3", duration=1, cover=make_image("Bild.png", size=64))

    window.add_files([source])
    wait_until(lambda: loaded(window))
    window.tab_bar.setCurrentIndex(1)
    QApplication.processEvents()

    tab = window.metadata_tab
    assert tab.cover.has_cover() and tab.cover.width() == 112
    assert tab.cover_details.fullText() == "64 × 64 · Quelldatei"
    assert tab.status.label.text() == STATUS_TEXTS[LookupState.NOT_FOUND]
    assert tab.replace_button.text() == "Ersetzen" and tab.search_button.text() == "Erneut suchen"
    assert not tab.wav_hint.isVisible()

    window.session.set_own_cover(window.selected_job() or 0, make_image("Eigenes.png", size=32))
    assert tab.cover_details.fullText() == "32 × 32 · Eigenes Bild"

    window.tab_bar.setCurrentIndex(0)
    click(window.export_tab.format_buttons[AudioFormat.WAV])
    window.tab_bar.setCurrentIndex(1)
    QApplication.processEvents()

    assert tab.wav_hint.isVisible()
    assert tab.wav_hint.text() == WAV_HINT == "WAV: Cover wird nicht gespeichert"
    assert layout_problems(window) == []


@pytest.mark.ffmpeg
def test_broken_file_is_marked_and_counted(
    window: MainWindow, make_audio: Callable[..., Path], tmp_path: Path
) -> None:
    good = make_audio("Gut.wav", duration=1)
    broken = tmp_path / "Kaputt.mp3"
    broken.write_text("kein Audio", encoding="utf-8")

    window.add_files([broken, good])
    wait_until(lambda: window.session.status().phase is QueuePhase.ERROR)
    QApplication.processEvents()

    assert window.queue_panel.heading.status.text() == "1 FEHLER"
    assert window.queue_panel.heading.status.dotColor() == theme.ERROR
    assert window.queue_panel.list.rows.status_text(0) == "Fehler"
    assert window.main_button.text() == "1 Datei konvertieren"
    assert layout_problems(window) == []


@pytest.mark.ffmpeg
def test_main_button_cancels_a_running_conversion(
    window: MainWindow, make_audio: Callable[..., Path]
) -> None:
    source = make_audio("Lang.wav", duration=600.0)
    window.session.set_online_search(False)
    click(window.export_tab.normalize_switch)  # two passes keep ffmpeg busy for a while

    window.add_files([source])
    # What the window shows counts: the button follows the queue a moment later.
    wait_until(lambda: window.main_button.text() == "1 Datei konvertieren")
    click(window.main_button)

    assert window.main_button.text() == "Abbrechen"
    click(window.main_button)
    wait_until(lambda: window.main_button.text() != "Abbrechen")

    (job,) = window.session.jobs()
    assert job.state in (JobState.CANCELLED, JobState.DONE)
    if job.state is JobState.CANCELLED:
        assert window.main_button.text() == "1 Datei konvertieren"
        assert list(source.parent.iterdir()) == [source], "the unfinished file is gone"


# --- Screenshots at both scales, in both languages ---------------------------


@pytest.mark.ffmpeg
@pytest.mark.parametrize("scale", ["1", "1.5"])
@pytest.mark.parametrize("language", ["de", "en"])
def test_screenshots_show_nothing_cut_off(tmp_path: Path, scale: str, language: str) -> None:
    """Nothing is cut off, squeezed or overlapping, and in English nothing is German."""
    script = Path(__file__).with_name("screenshots.py")
    env = {
        **os.environ,
        "QT_SCALE_FACTOR": scale,
        "QT_QPA_PLATFORM": "offscreen",
        i18n.LANG_ENV: language,
    }

    result = subprocess.run(
        [sys.executable, str(script), str(tmp_path)],
        capture_output=True,
        env=env,
        check=False,
        timeout=180,
    )

    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    report = json.loads(result.stdout)
    factor = float(scale)
    assert set(report) >= {
        "leer",
        "export",
        "metadaten",
        "metadaten-suche-aus",
        "export-wav-tempo",
        "einstellungen",
        "info",
        "ausschnitt",
        "zeilenmenue",
        "wiedergabe",
    }
    for name, shot in report.items():
        assert shot["language"] == language, name
        assert shot["logical"] == [1200, CLIENT_HEIGHT], name
        assert shot["pixels"] == [round(1200 * factor), round(CLIENT_HEIGHT * factor)], name
        assert shot["problems"] == [], name
        assert (tmp_path / shot["file"]).stat().st_size > 5000, name
