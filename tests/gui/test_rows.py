"""Export settings per row, converting again, removing rows and deleting files."""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from support import drag, layout_problems, wait_until

from tonspur.core.formats import AudioFormat
from tonspur.core.jobs import JobState
from tonspur.gui import shell
from tonspur.gui import window as window_module
from tonspur.gui.session import ExportOptions, Session
from tonspur.gui.window import MainWindow

MIDDLE = 60


def add(window: MainWindow, *files: Path) -> list[int]:
    window.session.set_online_search(False)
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


# --- 3. Removing rows and deleting files ------------------------------------------


@pytest.mark.ffmpeg
def test_row_is_removed_by_menu_and_by_the_delete_key(
    window: MainWindow, make_audio: Callable[..., Path], answers: list[tuple[str, str]]
) -> None:
    sources = [make_audio(f"{name}.wav", duration=1.0) for name in ("Eins", "Zwei", "Drei")]
    first, second, third = add(window, *sources)
    assert window.selected_job() == first

    assert menu_texts(window, 1) == [
        "Aus Warteschlange entfernen", "Fertige entfernen", "Warteschlange leeren",
    ]  # fmt: skip
    trigger(window, "Aus Warteschlange entfernen")

    assert [job.id for job in window.session.jobs()] == [first, third]
    assert window.queue_panel.heading.count.text() == "2"
    assert window.main_button.text() == "2 Dateien konvertieren"
    assert window.selected_job() == first, "another row was removed"
    assert answers == [], "a row without clips is removed without asking"
    assert all(source.exists() for source in sources), "no file is touched"

    # Entf removes the selected row; the one that moves up is selected.
    QTest.keyClick(window, Qt.Key.Key_Delete)
    assert [job.id for job in window.session.jobs()] == [third]
    assert window.selected_job() == third
    assert window.file_header.name.fullText() == "Drei.wav"
    QTest.keyClick(window, Qt.Key.Key_Delete)
    assert window.session.jobs() == [] and window.selected_job() is None
    assert window.waveform.duration() is None
    assert not window.main_button.isEnabled()
    QTest.keyClick(window, Qt.Key.Key_Delete)  # nothing left: nothing happens
    assert all(source.exists() for source in sources)

    # The queue goes on working after all that.
    (again,) = add(window, sources[0])
    convert(window)
    assert window.session.job(again).output == sources[0].with_suffix(".mp3")
    assert layout_problems(window) == []


@pytest.mark.ffmpeg
def test_delete_key_in_a_text_field_deletes_a_character(
    window: MainWindow, make_audio: Callable[..., Path]
) -> None:
    add(window, make_audio("Lied.wav", duration=1.0, tags={"title": "Abc"}))
    window.tab_bar.setCurrentIndex(1)
    field = window.metadata_tab.fields["title"]
    wait_until(lambda: field.text() == "Abc")
    field.setFocus()
    field.setCursorPosition(0)

    QTest.keyClick(field, Qt.Key.Key_Delete)

    assert field.text() == "bc" and len(window.session.jobs()) == 1


@pytest.mark.ffmpeg
def test_original_asks_before_it_takes_its_clips_along(
    window: MainWindow, make_audio: Callable[..., Path], answers: list[tuple[str, str]]
) -> None:
    first, second = add(
        window, make_audio("Eins.wav", duration=40.0), make_audio("Zwei.wav", duration=1.0)
    )
    set_trim(window, 10.5, 31.5)
    clip = window.make_clip()
    set_trim(window, 2.5, 8.5)
    other = window.make_clip()
    assert clip is not None and other is not None

    # A clip goes without a question and alone.
    window.remove_row(other)
    assert [job.id for job in window.session.jobs()] == [first, clip, second] and answers == []

    answers.reply = False  # type: ignore[attr-defined]
    QTest.keyClick(window, Qt.Key.Key_Delete)
    question = "Eins.wav aus der Warteschlange entfernen? Auch sein Ausschnitt wird entfernt."
    assert answers == [(question, "Entfernen")]
    assert len(window.session.jobs()) == 3, "refused"

    answers.reply = True  # type: ignore[attr-defined]
    window.select(clip)
    menu_texts(window, 0)
    trigger(window, "Aus Warteschlange entfernen")
    assert [job.id for job in window.session.jobs()] == [second]
    assert window.selected_job() == second, "the selected clip went with its original"
    assert window.queue_panel.list.rows.row_name(0) == "Zwei.wav"


@pytest.mark.ffmpeg
def test_removing_a_row_cancels_its_conversion(
    window: MainWindow, make_audio: Callable[..., Path]
) -> None:
    source = make_audio("Lang.wav", duration=600.0, sample_rate=8000)
    (job_id,) = add(window, source)
    window.export_tab.format_buttons[AudioFormat.FLAC].click()
    window.export_tab.normalize_switch.click()
    window.main_button.click()
    wait_until(lambda: window.session.job(job_id).state is JobState.RUNNING)

    window.remove_row(job_id)

    assert window.session.jobs() == []
    wait_until(lambda: not window.session.is_converting())
    wait_until(lambda: window.main_button.text() == "0 Dateien konvertieren")
    wait_until(lambda: window.queue_panel.heading.status.text() == "BEREIT")
    assert sorted(path.name for path in source.parent.glob("Lang*")) == ["Lang.wav"]


@pytest.mark.ffmpeg
def test_finished_rows_are_removed_together(
    window: MainWindow, make_audio: Callable[..., Path]
) -> None:
    sources = [make_audio(f"{name}.wav", duration=40.0) for name in ("Eins", "Zwei")]
    first, second = add(window, *sources)
    convert(window)
    (third,) = add(window, make_audio("Drei.wav", duration=1.0))
    window.select(first)
    wait_until(lambda: window.waveform.waveform() is not None)
    set_trim(window, 10.5, 31.5)
    clip = window.make_clip()  # the first is open again: its markers are whole again
    assert clip is not None
    convert_first = window.session.job(first).state
    assert convert_first is JobState.READY

    assert "Fertige entfernen" in menu_texts(window, 3)
    trigger(window, "Fertige entfernen")

    assert [job.id for job in window.session.jobs()] == [first, clip, third]
    assert all(path.with_suffix(".mp3").exists() for path in sources), "the files stay"

    # A finished original keeps its row while one of its clips is not finished.
    window.session.remove(third)
    convert(window)
    window.select(clip)
    window.export_tab.format_buttons[AudioFormat.OGG].click()
    window.remove_done()
    assert [job.id for job in window.session.jobs()] == [first, clip]
    convert(window)
    window.remove_done()
    assert window.session.jobs() == [] and window.selected_job() is None


@pytest.mark.ffmpeg
def test_clearing_the_queue_asks_and_keeps_every_file(
    window: MainWindow, make_audio: Callable[..., Path], answers: list[tuple[str, str]]
) -> None:
    sources = [make_audio(f"{name}.wav", duration=40.0) for name in ("Eins", "Zwei")]
    first, _second = add(window, *sources)
    convert(window)
    window.select(first)
    wait_until(lambda: window.waveform.waveform() is not None)
    set_trim(window, 10.5, 31.5)
    assert window.make_clip() is not None
    (third,) = add(window, make_audio("Drei.wav", duration=1.0))
    window.select(third)
    files = sorted(sources[0].parent.iterdir())

    answers.reply = False  # type: ignore[attr-defined]
    menu_texts(window, 2)
    trigger(window, "Warteschlange leeren")
    question = (
        "Warteschlange leeren? 4 Zeilen werden entfernt. "
        "Originale und fertige Dateien bleiben erhalten."
    )
    assert answers == [(question, "Leeren")]
    assert len(window.session.jobs()) == 4, "refused"
    assert window.selected_job() == third

    answers.reply = True  # type: ignore[attr-defined]
    menu_texts(window, 0)
    trigger(window, "Warteschlange leeren")

    assert len(answers) == 2
    assert window.session.jobs() == [] and window.selected_job() is None
    assert window.queue_panel.list.rows.row_count() == 0
    assert window.queue_panel.heading.count.text() == "0"
    assert window.waveform.duration() is None
    assert not window.main_button.isEnabled()
    assert sorted(sources[0].parent.iterdir()) == files, "no file is touched"
    assert window.clear_queue() is False and len(answers) == 2, "nothing to clear: no question"

    # The queue goes on working after all that.
    (again,) = add(window, make_audio("Vier.wav", duration=1.0))
    convert(window)
    assert window.session.job(again).state is JobState.DONE
    assert layout_problems(window) == []


@pytest.mark.ffmpeg
def test_clearing_the_queue_cancels_a_running_conversion(
    window: MainWindow, make_audio: Callable[..., Path], answers: list[tuple[str, str]]
) -> None:
    source = make_audio("Lang.wav", duration=600.0, sample_rate=8000)
    (job_id,) = add(window, source, make_audio("Kurz.wav", duration=1.0))[:1]
    window.export_tab.format_buttons[AudioFormat.FLAC].click()
    window.export_tab.normalize_switch.click()
    window.main_button.click()
    wait_until(lambda: window.session.job(job_id).state is JobState.RUNNING)

    assert window.clear_queue() is True

    assert answers == [
        (
            "Warteschlange leeren? 2 Zeilen werden entfernt. "
            "Originale und fertige Dateien bleiben erhalten. "
            "Die laufende Konvertierung wird abgebrochen.",
            "Leeren",
        )
    ]
    assert window.session.jobs() == []
    wait_until(lambda: not window.session.is_converting())
    wait_until(lambda: window.main_button.text() == "0 Dateien konvertieren")
    wait_until(lambda: window.queue_panel.heading.status.text() == "BEREIT")
    assert sorted(path.name for path in source.parent.glob("Lang*")) == ["Lang.wav"]


def test_one_row_is_named_in_the_singular(
    window: MainWindow, answers: list[tuple[str, str]]
) -> None:
    window.session.set_online_search(False)
    window.add_files([Path("Fehlt.wav")])
    answers.reply = False  # type: ignore[attr-defined]

    assert window.clear_queue() is False

    assert answers == [
        (
            "Warteschlange leeren? 1 Zeile wird entfernt. "
            "Originale und fertige Dateien bleiben erhalten.",
            "Leeren",
        )
    ]
    assert len(window.session.jobs()) == 1


@pytest.mark.ffmpeg
def test_file_made_by_tonspur_goes_to_the_recycle_bin(
    window: MainWindow,
    make_audio: Callable[..., Path],
    answers: list[tuple[str, str]],
    trash: Path,
) -> None:
    source = make_audio("Lied Ä.wav", duration=1.0)
    (job_id,) = add(window, source)
    assert "Datei löschen" not in menu_texts(window, 0), "nothing made yet"
    assert window.delete_file(job_id) is False
    convert(window)
    output = source.with_suffix(".mp3")

    answers.reply = False  # type: ignore[attr-defined]
    assert menu_texts(window, 0) == [
        "Im Ordner zeigen", "Datei löschen", "Aus Warteschlange entfernen", "Fertige entfernen",
        "Warteschlange leeren",
    ]  # fmt: skip
    trigger(window, "Datei löschen")
    assert answers == [("Lied Ä.mp3 in den Papierkorb verschieben?", "Löschen")]
    assert output.exists() and window.session.job(job_id).state is JobState.DONE

    answers.reply = True  # type: ignore[attr-defined]
    menu_texts(window, 0)
    trigger(window, "Datei löschen")

    assert not output.exists() and (trash / "Lied Ä.mp3").exists()
    assert source.exists(), "the original is never deleted"
    # The row stays and can be converted again.
    assert window.session.job(job_id).state is JobState.READY
    assert window.main_button.text() == "1 Datei konvertieren"
    assert "Datei löschen" not in menu_texts(window, 0)
    convert(window)
    assert window.session.job(job_id).output == output


@pytest.mark.ffmpeg
def test_row_remembers_the_files_it_made(
    window: MainWindow,
    make_audio: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    answers: list[tuple[str, str]],
    trash: Path,
) -> None:
    shown: list[Path] = []
    monkeypatch.setattr(window_module, "reveal_in_folder", lambda path: shown.append(path) or True)
    source = make_audio("Lied.wav", duration=1.0)
    (job_id,) = add(window, source)
    convert(window)
    first, second = source.with_suffix(".mp3"), source.with_name("Lied (1).mp3")

    # The row waits again; its file is still offered.
    window.export_tab.quality_buttons[128].click()
    assert window.session.job(job_id).state is JobState.READY
    assert menu_texts(window, 0) == [
        "Im Ordner zeigen", "Datei löschen", "Aus Warteschlange entfernen", "Fertige entfernen",
        "Warteschlange leeren",
    ]  # fmt: skip
    trigger(window, "Im Ordner zeigen")
    assert shown == [first]

    # Converted again and changed again: now the newer file is the one.
    convert(window)
    window.export_tab.quality_buttons[320].click()
    assert window.session.outputs(job_id) == [first, second]
    menu_texts(window, 0)
    trigger(window, "Datei löschen")
    assert answers == [("Lied (1).mp3 in den Papierkorb verschieben?", "Löschen")]
    assert not second.exists() and (trash / "Lied (1).mp3").exists() and first.exists()
    assert window.session.job(job_id).state is JobState.READY
    assert window.main_button.text() == "1 Datei konvertieren"

    # With the newest gone, the one before it is the last that exists.
    menu_texts(window, 0)
    trigger(window, "Im Ordner zeigen")
    assert shown == [first, first]
    first.unlink()
    assert menu_texts(window, 0) == [
        "Aus Warteschlange entfernen", "Fertige entfernen", "Warteschlange leeren",
    ]  # fmt: skip
    assert window.delete_file(job_id) is False
    assert source.exists()


def test_trash_that_refuses_is_reported(
    window: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    answers: list[tuple[str, str]],
) -> None:
    # The real call, without filling the recycle bin: a missing file cannot be moved.
    assert shell.move_to_trash(tmp_path / "fehlt.mp3") is False

    output = tmp_path / "Lied.mp3"
    output.write_bytes(b"x")
    warnings: list[str] = []
    monkeypatch.setattr(MainWindow, "_warn", lambda self, message: warnings.append(message))
    monkeypatch.setattr(window_module, "move_to_trash", lambda path: False)
    done = replace(
        window.session.job(window.session.add([tmp_path / "Lied.wav"])[0]),
        state=JobState.DONE,
        output=output,
    )
    monkeypatch.setattr(window.session, "job", lambda job_id: done)
    monkeypatch.setattr(window.session, "outputs", lambda job_id: [output])

    assert window.delete_file(done.id) is False
    assert warnings == ["Lied.mp3 konnte nicht in den Papierkorb verschoben werden."]
    assert output.exists()


# --- 4. File header -----------------------------------------------------------------


@pytest.mark.ffmpeg
def test_file_header_names_a_clip(window: MainWindow, make_audio: Callable[..., Path]) -> None:
    (job_id,) = add(window, make_audio("Lied Ä.mp4.wav", duration=40.0))
    set_trim(window, 10.5, 31.5)
    clip = window.make_clip()
    assert clip is not None
    assert window.file_header.name.fullText() == "Lied Ä.mp4.wav"

    window.select(clip)

    assert window.file_header.name.fullText() == "Lied Ä.mp4.wav · Ausschnitt"
    wait_until(lambda: layout_problems(window) == [])
    window.select(job_id)
    assert window.file_header.name.fullText() == "Lied Ä.mp4.wav"
