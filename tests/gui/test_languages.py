"""The window in English and Qt's own texts in the language of the window."""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication
from support import FakeLookup, visible_texts, wait_until

from i18n_catalog import untranslated
from tonspur.core import i18n
from tonspur.core.jobs import JobState
from tonspur.gui.app import install_qt_translations
from tonspur.gui.session import Session
from tonspur.gui.window import MainWindow


def qt_text(context: str, text: str) -> str:
    return QCoreApplication.translate(context, text)


def test_qt_dialogs_follow_the_language(qapp: QApplication) -> None:
    """Standard dialogs (folder choice, questions) and the menu of a text field come
    from Qt; its translations are loaded for German and left out for English."""
    try:
        assert install_qt_translations(qapp, "de") == ["qtbase", "qtmultimedia"]
        assert qt_text("QPlatformTheme", "Cancel") == "Abbrechen"
        assert qt_text("QLineEdit", "&Copy") == "&Kopieren"

        assert install_qt_translations(qapp, "en") == []
        assert qt_text("QPlatformTheme", "Cancel") == "Cancel"
        assert qt_text("QLineEdit", "&Copy") == "&Copy"
    finally:
        install_qt_translations(qapp, i18n.SOURCE_LANGUAGE)


@pytest.fixture
def english_window(qapp: QApplication, fake_lookup: FakeLookup) -> Iterator[MainWindow]:
    """The main window built in English, with the (faked) online search on."""
    i18n.set_language("en")
    window = MainWindow(Session(max_workers=2, online_search=True))
    window.show()
    qapp.processEvents()
    yield window
    window.close()
    qapp.processEvents()


def test_empty_window_in_english(english_window: MainWindow) -> None:
    window = english_window

    assert window.local_note.text() == "LOCAL PROCESSING · NO UPLOAD"
    assert window.online_label.text() == "ONLINE SEARCH"
    assert window.target_button.text() == "SAVE TO: NEXT TO ORIGINAL"
    assert window.main_button.text() == "Convert 0 files"
    assert window.tab_bar._titles == ["EXPORT", "METADATA & COVER"]
    assert window.queue_panel.heading.title.text() == "QUEUE"
    assert window.queue_panel.heading.status.text() == "READY"
    assert window.file_header.name.fullText() == "No file selected"
    assert window.export_tab.tempo_value.text() == "1.00×"
    assert window.export_tab.tempo_note.text() == "Original tempo\nClick center to reset"
    assert untranslated(visible_texts(window)) == []


@pytest.mark.ffmpeg
def test_window_with_files_and_a_clip_in_english(
    english_window: MainWindow, make_audio: Callable[..., Path]
) -> None:
    window = english_window
    source = make_audio("Track.wav", duration=4.0)

    (job_id,) = window.add_files([source])
    wait_until(lambda: window.session.job(job_id).state is JobState.READY)
    wait_until(lambda: window.main_button.text() == "Convert 1 file")
    window.waveform.trimChanged.emit(1.0, 3.0)
    clip_id = window.make_clip()
    assert clip_id is not None
    wait_until(lambda: window.main_button.text() == "Convert 2 files")

    rows = window.queue_panel.list.rows
    assert rows.row_name(1) == "Clip 00:01–00:03"
    window.select(clip_id)
    assert window.file_header.name.fullText() == "Track.wav · Clip"
    window.export_tab.tempo_dial.setTempo(0.8)
    assert window.export_tab.tempo_value.text() == "0.80×"
    assert window.export_tab.tempo_note.text() == "Pitch −3.9 semitones"
    menu = window.queue_panel.context_menu(job_id)
    assert menu is not None
    assert [action.text() for action in menu.actions() if action.text()] == [
        "Remove from queue",
        "Remove finished",
        "Clear queue",
    ]
    assert untranslated(visible_texts(window)) == []


def test_german_stays_the_source(window: MainWindow) -> None:
    """The ordinary window of the tests is German, the language of the code."""
    assert i18n.language() == "de"
    assert window.main_button.text() == "0 Dateien konvertieren"
    assert window.export_tab.tempo_value.text() == "1,00×"
