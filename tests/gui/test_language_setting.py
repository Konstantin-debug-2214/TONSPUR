"""The gear button, the settings field and changing the language while the window is
open (docs/design.md, "Einstellungen")."""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QPoint, QSettings
from PySide6.QtWidgets import QApplication, QWidget
from support import FakeLookup, layout_problems, visible_texts, wait_until

from i18n_catalog import untranslated
from tonspur.core import i18n
from tonspur.core.jobs import JobState
from tonspur.gui import settings as stored
from tonspur.gui.language import install_qt_translations
from tonspur.gui.session import Session
from tonspur.gui.widgets import Icon
from tonspur.gui.window import MainWindow, SettingsPopup


def click(widget: QWidget) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
    QApplication.processEvents()


def qt_cancel() -> str:
    """Qt's own word for "Cancel", as its standard dialogs show it."""
    return QCoreApplication.translate("QPlatformTheme", "Cancel")


def ini(tmp_path: Path) -> QSettings:
    return QSettings(str(tmp_path / "tonspur.ini"), QSettings.Format.IniFormat)


@pytest.fixture
def free_choice(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, fake_lookup: FakeLookup
) -> Iterator[None]:
    """No TONSPUR_LANG (the tests set it to German), Windows in German, the online
    search faked; afterwards the window language and Qt's are German again."""
    monkeypatch.delenv(i18n.LANG_ENV, raising=False)
    monkeypatch.setattr(i18n, "_windows_language", lambda: "de")
    monkeypatch.setattr(i18n, "_posix_language", lambda: "de")
    yield
    i18n.set_language(i18n.SOURCE_LANGUAGE)
    install_qt_translations(qapp, i18n.SOURCE_LANGUAGE)


def open_window(qapp: QApplication, settings: QSettings | None = None) -> MainWindow:
    window = MainWindow(Session(max_workers=2, online_search=True), settings=settings)
    window.show()
    qapp.processEvents()
    return window


def choose(window: MainWindow, choice: str | None) -> None:
    """Open the settings field and click the pill of ``choice`` (None = SYSTEM)."""
    if not window.settings_button.isChecked():
        click(window.settings_button)
    click(window.settings_popup.language_buttons[choice])


# --- The two buttons and the field ---------------------------------------------------


def test_gear_and_info_stand_side_by_side(window: MainWindow) -> None:
    gear, info = window.settings_button, window.info_button

    assert gear.size() == info.size() and gear.width() == 30
    assert gear.icon_shown() is Icon.GEAR and info.text() == "i"
    assert gear.y() == info.y()
    assert info.x() - (gear.x() + gear.width()) == 8, "gear left, i right, 8 px apart"
    assert info.mapTo(window, QPoint(info.width(), 0)).x() == 1200 - 28
    assert (gear.toolTip(), info.toolTip()) == ("Einstellungen", "Über Tonspur")


def test_gear_opens_the_settings_with_the_language(window: MainWindow) -> None:
    popup = window.settings_popup
    assert not popup.isVisible()

    click(window.settings_button)

    assert popup.isVisible() and window.settings_button.isChecked()
    assert popup.heading.text() == "SPRACHE"
    pills = popup.language_buttons
    assert [button.text() for button in pills.values()] == ["SYSTEM", "DEUTSCH", "ENGLISH"]
    assert list(pills) == [None, "de", "en"]
    assert pills[None].isChecked(), "the language of Windows by default"
    assert not popup.environment_note.isVisible() or popup.environment_note.text()
    assert layout_problems(window) == []
    corner = popup.mapTo(window, QPoint(popup.width(), 0))
    assert corner.x() == 1200 - 28, "flush right with the i"

    click(window.info_button)  # only one field is open at a time
    assert window.info_popup.isVisible() and not popup.isVisible()
    assert not window.settings_button.isChecked()

    click(window.settings_button)
    click(window.waveform)  # a click anywhere else closes it
    assert not popup.isVisible() and not window.settings_button.isChecked()


def test_info_field_shows_model_version_and_license(window: MainWindow) -> None:
    click(window.info_button)

    texts = [window.info_popup.title.text(), window.info_popup.license.text()]
    assert texts == ["TONSPUR TS · 1", "Freie Software unter der GPL-3.0 oder später"]
    assert window.info_popup.version.text().startswith("Version ")
    assert layout_problems(window) == []


def test_language_names_stay_in_their_own_language() -> None:
    assert i18n.native_name("de") == "DEUTSCH"
    assert i18n.native_name("en") == "ENGLISH"
    i18n.set_language("en")
    assert i18n.native_name("de") == "DEUTSCH", "whatever the language of the window"


# --- Changing the language -----------------------------------------------------------


@pytest.mark.ffmpeg
def test_language_changes_at_once_and_completely(
    qapp: QApplication, free_choice: None, make_audio: Callable[..., Path], tmp_path: Path
) -> None:
    """Every text, tooltip, menu and Qt's own texts follow at once; also the errors and
    notices of rows that were finished in the other language. No text stays behind."""
    window = open_window(qapp)
    try:
        alpha = make_audio("Alpha.wav", duration=4.0)
        beta = make_audio("Beta.wav", duration=2.0, channels=1)
        broken = tmp_path / "Gamma.mp3"
        broken.write_bytes(b"no audio at all")
        (alpha_id,) = window.add_files([alpha])
        beta_id, broken_id = window.add_files([beta, broken])
        session = window.session
        wait_until(lambda: session.job(broken_id).state is JobState.FAILED)
        for job_id in (alpha_id, beta_id):
            wait_until(lambda job_id=job_id: session.job(job_id).state is JobState.READY)
        # The mono file is converted with "remove vocals": done, with a notice.
        window.select(beta_id)
        window.export_tab.vocals_switch.click()
        session.convert()
        done = (alpha_id, beta_id)
        wait_until(lambda: all(session.job(job).state is JobState.DONE for job in done))
        assert session.job(beta_id).notices
        window.select(alpha_id)
        window.waveform.trimChanged.emit(1.0, 3.0)
        clip_id = window.make_clip()
        assert clip_id is not None
        window.select(clip_id)
        window.export_tab.tempo_dial.setTempo(0.8)
        # Compared below with the texts after switching back: nothing may still load.
        wait_until(lambda: window.waveform.waveform() is not None)
        assert qt_cancel() == "Abbrechen"
        german = visible_texts(window)

        choose(window, "en")

        assert i18n.language() == "en"
        english = visible_texts(window)
        assert untranslated(english, "en") == []
        assert english != german
        assert window.main_button.text() == "Convert 2 files"
        assert window.queue_panel.heading.status.text() == "1 ERROR"
        assert window.file_header.name.fullText() == "Alpha.wav · Clip"
        assert window.export_tab.tempo_note.text() == "Pitch −3.9 semitones"
        assert window.export_tab.tempo_value.text() == "0.80×"
        assert window.settings_popup.heading.text() == "LANGUAGE"
        assert window.choose_target_action.text() == "Choose folder …"
        rows = window.queue_panel.list.rows
        tooltips = [rows.tooltip_text(index) for index in range(rows.row_count())]
        assert any("vocals cannot be removed" in tip for tip in tooltips)
        assert any("Gamma.mp3" in tip and "Gesang" not in tip for tip in tooltips)
        menu = window.queue_panel.context_menu(broken_id)
        assert menu is not None
        assert "Remove from queue" in [action.text() for action in menu.actions()]
        menu.setParent(None)  # as if closed; a menu is made anew each time
        assert qt_cancel() == "Cancel", "Qt's standard dialogs follow"
        assert layout_problems(window) == []

        choose(window, "de")

        assert i18n.language() == "de"
        shown = visible_texts(window)
        # What ffmpeg itself wrote stays English in the error of the broken file.
        left_over = [text for text in untranslated(shown, "de") if "Invalid data" not in text]
        assert left_over == []
        assert any("Gamma.mp3 lässt sich nicht lesen" in text for text in shown)
        assert sorted(shown) == sorted(german), "exactly as before"
        assert qt_cancel() == "Abbrechen"
    finally:
        window.close()


def test_translation_check_finds_left_over_english() -> None:
    """The control: English left in the German window is found."""
    assert untranslated(["Convert 2 files", "2 Dateien konvertieren"], "de") == ["Convert 2 files"]
    assert untranslated(["SPRACHE", "LANGUAGE", "DEUTSCH", "ENGLISH"], "de") == ["LANGUAGE"]


@pytest.mark.ffmpeg
def test_conversion_goes_on_while_the_language_changes(
    qapp: QApplication, free_choice: None, make_audio: Callable[..., Path]
) -> None:
    window = open_window(qapp)
    try:
        source = make_audio("Alpha.wav", duration=30.0)
        (job_id,) = window.add_files([source])
        session = window.session
        wait_until(lambda: session.job(job_id).state is JobState.READY)
        window.export_tab.normalize_switch.click()  # two passes: time to switch
        session.convert()
        wait_until(lambda: session.job(job_id).state is JobState.RUNNING)
        assert window.main_button.text() == "Abbrechen"

        choose(window, "en")

        assert window.main_button.text() == "Cancel"
        assert window.queue_panel.heading.status.text().startswith("CONVERTING")
        # 30 s of audio in two passes takes about 5 s alone, but far longer when the
        # machine is busy (parallel workers, a build, a virus scanner): the default 20 s
        # of wait_until made this test fail now and then.
        wait_until(lambda: session.job(job_id).state is JobState.DONE, timeout=120)
        output = session.job(job_id).output
        assert output is not None and output.exists()
        assert window.queue_panel.heading.status.text() == "DONE"
    finally:
        window.close()


# --- TONSPUR_LANG, the system language and remembering the choice ----------------------


def test_environment_variable_takes_precedence(
    qapp: QApplication, free_choice: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(i18n.LANG_ENV, "de")
    settings = ini(tmp_path)
    window = open_window(qapp, settings)
    try:
        click(window.settings_button)
        note = window.settings_popup.environment_note
        assert note.isVisible()
        assert note.text() == "TONSPUR_LANG=de ist gesetzt und hat Vorrang."

        choose(window, "en")

        assert i18n.language() == "de", "the variable still decides"
        assert window.main_button.text() == "0 Dateien konvertieren"
        assert window.language_choice() == "en"
        assert stored.load_language(settings) == "en", "the choice is kept for later"
        assert layout_problems(window) == []
    finally:
        window.close()


def test_environment_note_in_english(qapp: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(i18n.LANG_ENV, "en")
    i18n.set_language("en")
    parent = QWidget()
    popup = SettingsPopup(parent, None)

    assert popup.heading.text() == "LANGUAGE"
    assert popup.environment_note.text() == "TONSPUR_LANG=en is set and takes precedence."


def test_system_follows_the_language_of_windows(
    qapp: QApplication, free_choice: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(i18n, "_windows_language", lambda: "fr")  # no catalogue: English
    monkeypatch.setattr(i18n, "_posix_language", lambda: "fr")
    window = open_window(qapp)
    try:
        choose(window, "de")
        assert i18n.language() == "de"

        choose(window, None)

        assert i18n.language() == "en"
        assert window.main_button.text() == "Convert 0 files"
        assert window.language_choice() is None
        assert not window.settings_popup.environment_note.isVisible()
    finally:
        window.close()


def test_choice_is_remembered(qapp: QApplication, free_choice: None, tmp_path: Path) -> None:
    settings = ini(tmp_path)
    assert stored.load_language(settings) is None, "first start: the language of Windows"
    window = open_window(qapp, settings)
    try:
        choose(window, "en")
    finally:
        window.close()

    assert settings.value("ui/language") == "en"
    assert stored.load_language(settings) == "en"
    again = open_window(qapp, settings)
    try:
        assert again.language_choice() == "en"
        assert again.settings_popup.language_buttons["en"].isChecked()
        choose(again, None)
        assert settings.value("ui/language") == "system"
        assert stored.load_language(settings) is None
    finally:
        again.close()


@pytest.mark.parametrize("value", ["", "fr", "system", "klingonisch"])
def test_unusable_stored_language_means_the_system(tmp_path: Path, value: str) -> None:
    settings = ini(tmp_path)
    settings.setValue("ui/language", value)

    assert stored.load_language(settings) is None


def test_start_uses_the_stored_choice(
    free_choice: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The order at the start: TONSPUR_LANG, then the setting, then Windows."""
    settings = ini(tmp_path)
    stored.save_language(settings, "en")

    assert i18n.setup(stored.load_language(settings)) == "en"
    monkeypatch.setenv(i18n.LANG_ENV, "de")
    assert i18n.setup(stored.load_language(settings)) == "de"
    monkeypatch.delenv(i18n.LANG_ENV)
    stored.save_language(settings, None)
    assert i18n.setup(stored.load_language(settings)) == "de", "Windows is German"


def test_command_line_ignores_the_setting_of_the_interface() -> None:
    """The CLI chooses its language without the settings of the GUI."""
    import ast

    from i18n_catalog import SOURCE

    code = (SOURCE / "cli.py").read_text(encoding="utf-8")
    imported = {
        node.module
        for node in ast.walk(ast.parse(code))
        if isinstance(node, ast.ImportFrom) and node.module
    }
    assert not {module for module in imported if module.startswith("tonspur.gui")}
    assert "i18n.setup()" in code
