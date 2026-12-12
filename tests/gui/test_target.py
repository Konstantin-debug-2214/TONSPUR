"""Target folder in the footer and the context menu of the queue rows."""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QWidgetAction
from shiboken6 import isValid
from support import FakeLookup, footer_problems, layout_problems, wait_until

from tonspur.core.formats import AudioFormat
from tonspur.core.jobs import ExportSettings, JobSnapshot, JobState
from tonspur.gui import shell, theme
from tonspur.gui.session import Session
from tonspur.gui.settings import load_out_dir, save_out_dir
from tonspur.gui.window import MainWindow, target_text


def ini_settings(tmp_path: Path) -> QSettings:
    return QSettings(str(tmp_path / "tonspur.ini"), QSettings.Format.IniFormat)


def choose(monkeypatch: pytest.MonkeyPatch, folder: Path | None) -> list[str]:
    """Let the folder dialog answer with ``folder`` (None = cancelled); returns the
    folders the dialog was opened in."""
    opened: list[str] = []

    def dialog(parent: object, title: str, start: str = "") -> str:
        opened.append(start)
        return str(folder) if folder is not None else ""

    monkeypatch.setattr(QFileDialog, "getExistingDirectory", dialog)
    return opened


def snapshot(job_id: int, name: str, state: JobState = JobState.READY) -> JobSnapshot:
    return JobSnapshot(
        id=job_id,
        source=Path(name),
        settings=ExportSettings(AudioFormat.MP3),
        state=state,
        progress=0.0,
        info=None,
        output=None,
        error=None,
    )


# --- Target folder -----------------------------------------------------------


def test_target_pill_stands_left_of_the_main_button(window: MainWindow) -> None:
    pill, main = window.target_button, window.main_button

    assert pill.text() == "ZIEL: NEBEN ORIGINAL"
    assert pill.geometry().right() < main.geometry().left()
    assert pill.geometry().center().y() == pytest.approx(main.geometry().center().y(), abs=1)
    assert main.mapTo(window, QPoint(0, 0)).x() + main.width() == 1172, "the main button stays"
    assert window.session.out_dir is None
    assert "neben das Original" in pill.toolTip()
    # Outlined and labelled like a heading, not a second main button.
    image = pill.grab().toImage()
    assert image.pixelColor(pill.width() // 2, 3).name().upper() == theme.SURFACE
    assert layout_problems(window) == []


def test_target_text() -> None:
    assert target_text(None) == "ZIEL: NEBEN ORIGINAL"
    assert target_text(Path("D:/Musik/Export Ü")) == "ZIEL: Export Ü"
    assert target_text(Path("D:/")) in ("ZIEL: D:\\", "ZIEL: D:/")
    long = target_text(Path("C:/Ein sehr langer Ordnername der kein Ende nimmt"))
    assert long == "ZIEL: Ein sehr langer Ordnername…" and len(long) <= 34


def test_click_offers_to_choose_a_folder_or_to_go_back(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    folder = tmp_path / "Export Ü"
    folder.mkdir()
    opened = choose(monkeypatch, folder)
    menu = window.target_menu
    assert [action.text() for action in menu.actions()] == ["Ordner wählen …", "Neben Original"]
    assert not window.reset_target_action.isEnabled(), "nothing to go back from yet"

    QTest.mouseClick(window.target_button, Qt.MouseButton.LeftButton)
    assert menu.isVisible()
    menu.close()
    window.choose_target_action.trigger()

    assert opened == [""]
    assert window.session.out_dir == folder
    assert window.target_button.text() == "ZIEL: Export Ü"
    assert str(folder) in window.target_button.toolTip()
    assert window.reset_target_action.isEnabled()
    assert layout_problems(window) == []

    # Cancelling the dialog keeps the folder; the dialog opens where it is.
    choose_again = choose(monkeypatch, None)
    window.choose_target_action.trigger()
    assert choose_again == [str(folder)] and window.session.out_dir == folder

    window.reset_target_action.trigger()

    assert window.session.out_dir is None
    assert window.target_button.text() == "ZIEL: NEBEN ORIGINAL"
    assert not window.reset_target_action.isEnabled()


def test_long_folder_name_fits_into_the_footer(window: MainWindow, tmp_path: Path) -> None:
    folder = tmp_path / "Ein ausgesprochen langer Ordnername für sehr viele Lieder"
    folder.mkdir()

    window.set_target_folder(folder)
    QApplication.processEvents()

    assert window.target_button.text().endswith("…")
    assert window.target_button.geometry().right() < window.main_button.geometry().left()
    assert footer_problems(window) == [], "note, switch, pill and button side by side"
    assert layout_problems(window) == []


def test_target_folder_is_remembered(
    qapp: QApplication, fake_lookup: FakeLookup, tmp_path: Path
) -> None:
    folder = tmp_path / "Fertig"
    folder.mkdir()
    first = MainWindow(Session(max_workers=1), settings=ini_settings(tmp_path))
    first.show()
    assert first.session.out_dir is None, "the very first start writes next to the original"

    first.set_target_folder(folder)
    first.close()

    second = MainWindow(Session(max_workers=1), settings=ini_settings(tmp_path))
    second.show()
    assert second.session.out_dir == folder
    assert second.target_button.text() == "ZIEL: Fertig"

    second.reset_target_action.trigger()
    second.close()

    third = MainWindow(Session(max_workers=1), settings=ini_settings(tmp_path))
    assert third.session.out_dir is None and third.target_button.text() == "ZIEL: NEBEN ORIGINAL"
    third.close()


def test_remembered_folder_that_is_gone_counts_as_not_chosen(tmp_path: Path) -> None:
    settings = ini_settings(tmp_path)
    folder = tmp_path / "Weg"
    folder.mkdir()
    save_out_dir(settings, folder)
    assert load_out_dir(settings) == folder

    folder.rmdir()

    assert load_out_dir(settings) is None
    save_out_dir(settings, None)
    assert load_out_dir(settings) is None
    assert load_out_dir(ini_settings(tmp_path / "leer")) is None


@pytest.mark.ffmpeg
def test_converted_files_go_to_the_target_folder(
    window: MainWindow, make_audio: Callable[..., Path], tmp_path: Path
) -> None:
    window.session.set_online_search(False)
    folder = tmp_path / "Ziel mit Ümlaut"
    folder.mkdir()
    first, second = window.add_files(
        [make_audio("Eins.wav", duration=1.0), make_audio("Zwei.wav", duration=1.0)]
    )
    wait_until(lambda: window.main_button.text() == "2 Dateien konvertieren")

    window.set_target_folder(folder)
    window.export_tab.format_buttons[AudioFormat.FLAC].click()
    window.export_tab.apply_button.click()
    window.main_button.click()
    wait_until(lambda: window.queue_panel.heading.status.text() == "FERTIG")

    jobs = {job.id: job for job in window.session.jobs()}
    assert jobs[first].settings.out_dir == jobs[second].settings.out_dir == folder
    assert jobs[first].output == folder / "Eins.flac"
    assert sorted(path.name for path in folder.iterdir()) == ["Eins.flac", "Zwei.flac"]

    # Back next to the original: only files converted from now on.
    window.reset_target_action.trigger()
    (third,) = window.add_files([make_audio("Drei.wav", duration=1.0)])
    wait_until(lambda: window.main_button.text() == "1 Datei konvertieren")
    window.main_button.click()
    wait_until(lambda: window.queue_panel.heading.status.text() == "FERTIG")

    source = window.session.job(third).source
    assert window.session.job(third).output == source.with_suffix(".flac")
    assert window.session.job(third).settings.out_dir is None


# --- Context menu of the rows ------------------------------------------------


def right_click(window: MainWindow, row: int) -> None:
    rows = window.queue_panel.list.rows
    position = rows.row_rect(row).center()
    event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, position, rows.mapToGlobal(position))
    QApplication.sendEvent(rows, event)
    QApplication.processEvents()


@pytest.fixture
def launched(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """Commands handed to the shell instead of really starting the Explorer."""
    commands: list[object] = []
    monkeypatch.setattr(shell, "_launch", commands.append)
    monkeypatch.setattr(shell.sys, "platform", "win32")
    return commands


def test_finished_row_can_be_shown_in_its_folder(
    window: MainWindow, launched: list[object], tmp_path: Path
) -> None:
    output = tmp_path / "Ordner mit Ü" / "Fertiges Lied.mp3"
    output.parent.mkdir()
    output.write_bytes(b"x")
    jobs = [
        replace(snapshot(1, "Fertiges Lied.wav", JobState.DONE), output=output),
        snapshot(2, "Wartet.wav"),
    ]
    window.queue_panel.set_jobs(jobs, selected=2)
    QApplication.processEvents()

    right_click(window, 0)

    menu = window.queue_panel.menu
    assert menu is not None and menu.isVisible()
    assert [action.text() for action in menu.actions()] == [
        "Im Ordner zeigen", "Datei löschen", "", "Aus Warteschlange entfernen", "Fertige entfernen",
        "Warteschlange leeren",
    ]  # fmt: skip
    assert menu.actions()[2].isSeparator()

    menu.actions()[0].trigger()
    menu.close()

    assert launched == [f'explorer /select,"{output.resolve()}"']
    assert window.selected_job() is None, "a right click does not select the row"


def test_rows_that_are_not_finished_can_only_be_removed(window: MainWindow) -> None:
    jobs = [
        snapshot(1, "Wartet.wav"),
        snapshot(2, "Läuft.wav", JobState.RUNNING),
        snapshot(3, "Abgebrochen.wav", JobState.CANCELLED),
    ]
    window.queue_panel.set_jobs(jobs, selected=1)
    QApplication.processEvents()

    for row in range(3):
        right_click(window, row)
        menu = window.queue_panel.menu
        assert menu is not None
        remove, remove_done, clear = menu.actions()
        assert remove.text() == "Aus Warteschlange entfernen" and remove.isEnabled()
        assert remove_done.text() == "Fertige entfernen" and not remove_done.isEnabled()
        assert clear.text() == "Warteschlange leeren" and clear.isEnabled()
        menu.close()

    assert window.queue_panel.context_menu(99) is None


def test_failed_row_shows_its_error_message(window: MainWindow, launched: list[object]) -> None:
    error = (
        "ffmpeg ist fehlgeschlagen (Code 1). Kaputt.mp3: Invalid data found when "
        "processing input, und noch viel mehr Text, der umbrochen werden muss."
    )
    jobs = [replace(snapshot(1, "Kaputt.mp3", JobState.FAILED), error=error)]
    window.queue_panel.set_jobs(jobs, selected=None)
    QApplication.processEvents()

    right_click(window, 0)

    menu = window.queue_panel.menu
    assert menu is not None and menu.isVisible()
    action, separator, remove, _remove_done, _clear = menu.actions()
    assert separator.isSeparator() and remove.text() == "Aus Warteschlange entfernen"
    assert isinstance(action, QWidgetAction)
    label = action.defaultWidget()
    assert isinstance(label, QLabel)
    assert label.text() == error and label.property("tone") == "error"
    assert label.wordWrap() and label.width() == theme.MENU_TEXT_WIDTH
    assert label.heightForWidth(label.width()) <= label.height(), "the whole message shows"
    assert menu.width() < 400, "a long message wraps instead of widening the menu"
    menu.close()
    assert launched == []


def test_new_menu_replaces_the_one_that_is_open(window: MainWindow, tmp_path: Path) -> None:
    output = tmp_path / "Lied.mp3"
    output.write_bytes(b"x")
    jobs = [
        replace(snapshot(1, "Lied.wav", JobState.DONE), output=output),
        replace(snapshot(2, "Kaputt.mp3", JobState.FAILED), error="kaputt"),
    ]
    window.queue_panel.set_jobs(jobs, selected=None)
    QApplication.processEvents()

    right_click(window, 0)
    first = window.queue_panel.menu
    right_click(window, 1)

    second = window.queue_panel.menu
    assert first is not None and second is not None and second is not first
    # The first one is closed and on its way out, or gone already.
    assert not isValid(first) or not first.isVisible()
    assert second.isVisible()
    second.close()


def test_reveal_falls_back_to_the_folder_if_the_file_is_gone(
    window: MainWindow,
    launched: list[object],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    opened: list[str] = []
    warnings: list[str] = []
    monkeypatch.setattr(
        shell.QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()) or True
    )
    monkeypatch.setattr(window, "_warn", warnings.append)

    window.queue_panel.revealRequested.emit(tmp_path / "Gelöscht.mp3")

    assert launched == [] and warnings == []
    assert [Path(path) for path in opened] == [tmp_path]

    window.queue_panel.revealRequested.emit(tmp_path / "Ordner weg" / "Lied.mp3")

    assert warnings == ["Lied.mp3 ist nicht mehr vorhanden."]


def test_explorer_that_does_not_start_is_reported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def broken(command: str) -> None:
        raise OSError("kein Explorer")

    monkeypatch.setattr(shell.sys, "platform", "win32")
    monkeypatch.setattr(shell, "_launch", broken)
    target = tmp_path / "Lied.mp3"
    target.write_bytes(b"x")

    assert shell.reveal_in_folder(target) is False


@pytest.mark.ffmpeg
def test_converted_file_is_revealed_from_the_real_queue(
    window: MainWindow, launched: list[object], make_audio: Callable[..., Path], tmp_path: Path
) -> None:
    window.session.set_online_search(False)
    broken = tmp_path / "Kaputt.mp3"
    broken.write_text("kein Audio", encoding="utf-8")
    window.add_files([make_audio("Lied.wav", duration=1.0), broken])
    wait_until(lambda: window.session.pending_count() == 1)
    wait_until(lambda: window.queue_panel.list.rows.status_text(1) == "Fehler")

    right_click(window, 0)
    waiting = window.queue_panel.menu
    assert waiting is not None
    assert "Im Ordner zeigen" not in [action.text() for action in waiting.actions()]
    waiting.close()

    window.main_button.click()
    wait_until(lambda: window.session.jobs()[0].state is JobState.DONE)
    wait_until(lambda: window.queue_panel.list.rows.status_text(0) in ("fertig", "gewählt"))
    right_click(window, 0)
    menu = window.queue_panel.menu
    assert menu is not None
    menu.actions()[0].trigger()
    menu.close()

    output = window.session.jobs()[0].output
    assert output is not None and launched == [f'explorer /select,"{output.resolve()}"']

    right_click(window, 1)
    menu = window.queue_panel.menu
    assert menu is not None
    label = menu.actions()[0].defaultWidget()  # type: ignore[attr-defined]
    assert "Kaputt.mp3" in label.text()
    menu.close()
