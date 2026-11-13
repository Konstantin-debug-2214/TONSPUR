"""Export settings per row, converting again, removing rows and deleting files."""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QSettings
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication
from support import drag, layout_problems, wait_until

from tonspur.core.formats import AudioFormat
from tonspur.core.jobs import JobState
from tonspur.gui import window as window_module
from tonspur.gui.session import ExportOptions, Session
from tonspur.gui.window import MainWindow

MIDDLE = 60


def add(window: MainWindow, *files: Path) -> list[int]:
    window.session.auto_lookup = False
    ids = window.add_files(list(files))
    wait_until(lambda: window.waveform.waveform() is not None)
    wait_until(lambda: all(window.session.job(job_id).info is not None for job_id in ids))
    wait_until(lambda: window.main_button.text() != "0 Dateien konvertieren")
    return ids


def set_trim(window: MainWindow, start: float, end: float) -> None:
    view = window.waveform
    drag(view, QPoint(view.marker_x(1), MIDDLE), QPoint(round(view.x_at(end)), MIDDLE))
    drag(view, QPoint(view.marker_x(0), MIDDLE), QPoint(round(view.x_at(start)), MIDDLE))


def convert(window: MainWindow) -> None:
    window.main_button.click()
    wait_until(lambda: not window.session.is_converting() and window.session.pending_count() == 0)
    wait_until(lambda: window.main_button.text() == "0 Dateien konvertieren")


def formats(window: MainWindow) -> list[str]:
    rows = window.queue_panel.list.rows
    return [rows.format_text(index) for index in range(rows.row_count())]


def menu_texts(window: MainWindow, row: int) -> list[str]:
    rows = window.queue_panel.list.rows
    position = rows.row_rect(row).center()
    event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, position, rows.mapToGlobal(position))
    QApplication.sendEvent(rows, event)
    QApplication.processEvents()
    menu = window.queue_panel.menu
    assert menu is not None
    return [action.text() for action in menu.actions() if not action.isSeparator()]


def trigger(window: MainWindow, text: str) -> None:
    menu = window.queue_panel.menu
    assert menu is not None
    (action,) = (action for action in menu.actions() if action.text() == text)
    assert action.isEnabled()
    action.trigger()
    menu.close()
    QApplication.processEvents()


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Questions the window asks; each is answered with yes. Put "no" into
    ``answers.reply`` to refuse."""

    class Asked(list[tuple[str, str]]):
        reply = True

    asked = Asked()

    def confirm(self: MainWindow, question: str, action: str) -> bool:
        asked.append((question, action))
        return asked.reply

    monkeypatch.setattr(MainWindow, "_confirm", confirm)
    return asked


@pytest.fixture
def trash(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Stands in for the recycle bin: files are moved into this folder."""
    folder = tmp_path / "Papierkorb"
    folder.mkdir()

    def move(path: Path) -> bool:
        path.rename(folder / path.name)
        return True

    monkeypatch.setattr(window_module, "move_to_trash", move)
    return folder


# --- 1. Export settings per row ---------------------------------------------------


@pytest.mark.ffmpeg
def test_export_settings_belong_to_the_selected_row(
    window: MainWindow, make_audio: Callable[..., Path]
) -> None:
    first, second = add(
        window, make_audio("Eins.wav", duration=40.0), make_audio("Zwei.wav", duration=2.0)
    )
    tab = window.export_tab
    assert formats(window) == ["MP3", "MP3"]

    tab.format_buttons[AudioFormat.OGG].click()
    tab.quality_buttons[192].click()
    tab.normalize_switch.click()
    tab.vocals_switch.click()
    tab.tempo_dial.setTempo(1.25)

    changed = ExportOptions(AudioFormat.OGG, 192, True, 1.25, True)
    assert window.session.options_for(first) == changed
    assert window.session.options_for(second) == ExportOptions()
    assert formats(window) == ["OGG", "MP3"], "each row shows its target format"

    # The tab shows what belongs to the row that is selected.
    window.select(second)
    assert tab.options() == ExportOptions()
    assert tab.format_buttons[AudioFormat.MP3].isChecked()
    assert tab.quality_buttons[320].isChecked() and not tab.normalize_switch.isChecked()
    assert not tab.vocals_switch.isChecked() and tab.tempo_dial.tempo() == 1.0
    assert window.session.options_for(first) == changed, "looking changes nothing"
    tab.format_buttons[AudioFormat.WAV].click()
    assert tab.lossless_hint.isVisible()
    window.select(first)
    assert tab.options() == changed and not tab.lossless_hint.isVisible()
    assert tab.tempo_value.text() == "1,25×"
    assert formats(window) == ["OGG", "WAV"]

    # A clip has its own settings as well. It starts with those of its original, not
    # with the ones used last (WAV).
    set_trim(window, 10.5, 31.5)
    clip = window.make_clip()
    assert clip is not None
    assert window.session.options == replace(ExportOptions(), format=AudioFormat.WAV)
    assert window.session.options_for(clip) == changed
    assert formats(window) == ["OGG", "OGG", "WAV"], "a clip shows its format too"
    window.select(clip)
    tab.format_buttons[AudioFormat.FLAC].click()
    assert formats(window) == ["OGG", "FLAC", "WAV"]
    assert layout_problems(window) == []

    convert(window)
    names = [job.output.name for job in window.session.jobs() if job.output is not None]
    # "Zwei.wav" is the source itself, so its conversion to WAV gets the next name.
    assert names == ["Eins.ogg", "Eins – Ausschnitt 00.10–00.31.flac", "Zwei (1).wav"]
    one = window.session.job(first).settings
    assert (one.quality, one.normalize, one.tempo, one.remove_vocals) == (192, True, 1.25, True)


@pytest.mark.ffmpeg
def test_new_files_start_with_the_settings_used_last(
    qapp: QApplication, make_audio: Callable[..., Path], tmp_path: Path
) -> None:
    settings = QSettings(str(tmp_path / "tonspur.ini"), QSettings.Format.IniFormat)
    window = MainWindow(Session(max_workers=2), settings=settings)
    window.show()
    try:
        (first,) = add(window, make_audio("Eins.wav", duration=1.0))
        window.export_tab.format_buttons[AudioFormat.M4A].click()
        window.export_tab.quality_buttons[128].click()

        (second,) = window.add_files([make_audio("Zwei.wav", duration=1.0)])

        used = ExportOptions(AudioFormat.M4A, 128)
        assert window.session.options_for(second) == used == window.session.options
        assert window.selected_job() == second and window.export_tab.options() == used
        # Changing the new one leaves the first alone but is what the next start finds.
        window.export_tab.format_buttons[AudioFormat.FLAC].click()
        assert window.session.options_for(first) == used
    finally:
        window.close()
    again = MainWindow(Session(max_workers=1), settings=settings)
    try:
        assert again.export_tab.options().format is AudioFormat.FLAC
    finally:
        again.close()


@pytest.mark.ffmpeg
def test_apply_to_all_copies_the_settings_to_every_row(
    window: MainWindow, make_audio: Callable[..., Path]
) -> None:
    button = window.export_tab.apply_button
    assert button.text() == "Auf alle anwenden" and not button.isEnabled()
    first, second = add(
        window, make_audio("Eins.wav", duration=40.0), make_audio("Zwei.wav", duration=2.0)
    )
    set_trim(window, 10.5, 31.5)
    clip = window.make_clip()
    assert clip is not None and button.isEnabled()
    assert layout_problems(window) == []
    tab = window.export_tab
    assert button.geometry().bottom() <= tab.rect().bottom()

    tab.format_buttons[AudioFormat.FLAC].click()
    tab.tempo_dial.setTempo(0.8)
    assert formats(window) == ["FLAC", "MP3", "MP3"]

    button.click()

    wanted = replace(ExportOptions(), format=AudioFormat.FLAC, tempo=0.8)
    assert [window.session.options_for(job) for job in (first, clip, second)] == [wanted] * 3
    assert formats(window) == ["FLAC", "FLAC", "FLAC"]
    window.select(second)
    assert tab.options() == wanted


# --- 2. Converting again -----------------------------------------------------------


@pytest.mark.ffmpeg
def test_finished_row_counts_again_after_a_change(
    window: MainWindow, make_audio: Callable[..., Path]
) -> None:
    source = make_audio("Lied.wav", duration=40.0)
    first, second = add(window, source, make_audio("Zwei.wav", duration=1.0))
    rows = window.queue_panel.list.rows
    convert(window)
    assert not window.main_button.isEnabled()
    assert window.queue_panel.heading.status.text() == "FERTIG"

    # An export setting of the first row: only that row is to be converted again.
    window.export_tab.quality_buttons[128].click()

    assert window.main_button.text() == "1 Datei konvertieren" and window.main_button.isEnabled()
    assert window.session.job(first).state is JobState.READY
    assert window.session.job(second).state is JobState.DONE
    assert rows.status_text(1) == "fertig"
    assert window.queue_panel.heading.status.text() == "BEREIT"
    convert(window)
    assert window.session.job(first).output == source.with_name("Lied (1).mp3")
    assert source.with_suffix(".mp3").exists(), "the old file stays"

    # A marker does the same.
    set_trim(window, 10.5, 31.5)
    assert window.main_button.text() == "1 Datei konvertieren"
    convert(window)
    assert window.session.job(first).output == source.with_name("Lied (2).mp3")

    # Looking at another row, or setting what is set already, changes nothing.
    window.select(second)
    window.select(first)
    window.export_tab.quality_buttons[128].click()
    assert window.main_button.text() == "0 Dateien konvertieren"

    # "Auf alle anwenden" reopens the rows it changes, not the others.
    window.export_tab.apply_button.click()
    assert window.session.job(first).state is JobState.DONE
    assert window.session.job(second).state is JobState.READY
    assert window.main_button.text() == "1 Datei konvertieren"
