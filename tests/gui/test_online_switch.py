"""The switch "ONLINE-SUCHE" in the footer: off by default, and off the window opens no
network connection at all."""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from support import FakeLookup, footer_problems, layout_problems, wait_until

from network_guard import NetworkGuard
from tonspur.core import lookup
from tonspur.core.jobs import JobState
from tonspur.gui.metadata_tab import STATUS_TEXTS
from tonspur.gui.session import LookupState, Session
from tonspur.gui.settings import load_online_search
from tonspur.gui.widgets import Switch
from tonspur.gui.window import MainWindow, files_text

OFF_TEXT = "Online-Suche ausgeschaltet – in der Fußzeile einschalten"
TAGS = {"artist": "Stadtlicht", "title": "Nachtfahrt"}


def ini(path: Path) -> QSettings:
    return QSettings(str(path / "tonspur.ini"), QSettings.Format.IniFormat)


@pytest.fixture
def guard(monkeypatch: pytest.MonkeyPatch) -> NetworkGuard:
    """Nothing leaves the computer; the real online service is in place."""
    monkeypatch.delenv(lookup.ACOUSTID_KEY_ENV, raising=False)
    monkeypatch.setattr(lookup, "_default_service", None)
    network = NetworkGuard()
    network.install(monkeypatch)
    return network


@pytest.fixture
def make_window(qapp: QApplication) -> Iterator[Callable[..., MainWindow]]:
    windows: list[MainWindow] = []

    def make(settings: QSettings | None = None) -> MainWindow:
        window = MainWindow(Session(max_workers=2), settings=settings)
        window.show()
        qapp.processEvents()
        windows.append(window)
        return window

    yield make
    for window in windows:
        window.close()
    qapp.processEvents()


def show_metadata(window: MainWindow) -> None:
    window.tab_bar.setCurrentIndex(1)
    QApplication.processEvents()


def test_off_by_default(tmp_path: Path) -> None:
    assert not Session().online_search
    assert load_online_search(ini(tmp_path)) is False, "empty settings mean off"


@pytest.mark.ffmpeg
def test_first_start_opens_no_connection(
    guard: NetworkGuard,
    make_window: Callable[..., MainWindow],
    make_audio: Callable[..., Path],
    tmp_path: Path,
) -> None:
    """Empty settings, as on the very first start: the switch is off, and adding,
    listening and converting a file never reach out to the network."""
    window = make_window(ini(tmp_path))
    session, tab = window.session, window.metadata_tab
    assert not session.online_search and not window.online_switch.isChecked()

    (job_id,) = window.add_files([make_audio("Nachtfahrt.mp3", duration=2.0, tags=TAGS)])
    wait_until(lambda: session.metadata(job_id).lookup is LookupState.OFF)
    show_metadata(window)

    assert tab.status.label.text() == OFF_TEXT
    assert not tab.search_button.isEnabled(), "Erneut suchen is locked"
    assert tab.fields["title"].text() == "Nachtfahrt", "the tags of the source are there"
    session.search_again(job_id)  # even when asked directly
    assert session.metadata(job_id).lookup is LookupState.OFF

    # Everything else works as usual: listening and converting.
    window.toggle_playback()
    wait_until(window.player.is_playing)
    window.toggle_playback()
    window.main_button.click()
    wait_until(lambda: session.job(job_id).state is JobState.DONE)

    assert guard.attempts == []
    assert load_online_search(ini(tmp_path)) is False, "nothing was switched on"


@pytest.mark.ffmpeg
def test_window_without_settings_opens_no_connection(
    guard: NetworkGuard, make_window: Callable[..., MainWindow], make_audio: Callable[..., Path]
) -> None:
    window = make_window()
    (job_id,) = window.add_files([make_audio("Nachtfahrt.mp3", duration=2.0, tags=TAGS)])
    wait_until(lambda: window.session.metadata(job_id).lookup is LookupState.OFF)

    assert guard.attempts == []


@pytest.mark.ffmpeg
def test_switched_on_the_search_goes_to_musicbrainz(
    guard: NetworkGuard, make_window: Callable[..., MainWindow], make_audio: Callable[..., Path]
) -> None:
    """The control: the guard does see the requests of the online search."""
    window = make_window()
    (job_id,) = window.add_files([make_audio("Nachtfahrt.mp3", duration=2.0, tags=TAGS)])
    wait_until(lambda: window.session.metadata(job_id).lookup is LookupState.OFF)
    assert guard.attempts == []

    window.online_switch.click()
    wait_until(lambda: window.session.metadata(job_id).lookup is LookupState.UNAVAILABLE)

    assert guard.hosts() == {"musicbrainz.org"}


@pytest.mark.ffmpeg
def test_switch_starts_and_stops_the_search(
    fake_lookup: FakeLookup,
    make_window: Callable[..., MainWindow],
    make_audio: Callable[..., Path],
    tmp_path: Path,
) -> None:
    window = make_window(ini(tmp_path))
    session, tab = window.session, window.metadata_tab
    show_metadata(window)

    (job_id,) = window.add_files([make_audio("Nachtfahrt.mp3", duration=2.0, tags=TAGS)])
    wait_until(lambda: session.metadata(job_id).lookup is LookupState.OFF)
    assert fake_lookup.requests == []
    assert tab.status.label.text() == OFF_TEXT and not tab.search_button.isEnabled()
    assert layout_problems(window) == []

    window.online_switch.click()  # on: the file that has not been searched is searched now
    assert session.online_search and load_online_search(ini(tmp_path)) is True
    wait_until(lambda: session.metadata(job_id).lookup is LookupState.FOUND)
    assert fake_lookup.requests, "searched"
    assert tab.status.label.text() == STATUS_TEXTS[LookupState.FOUND]
    assert tab.search_button.isEnabled()

    # A file added while it is on is searched right away.
    (second_id,) = window.add_files([make_audio("Zweites.mp3", duration=2.0, tags=TAGS)])
    wait_until(lambda: session.metadata(second_id).lookup is LookupState.FOUND)

    # Off again: what was found stays, the status says that nothing is searched.
    window.online_switch.click()
    assert load_online_search(ini(tmp_path)) is False
    window.select(job_id)
    QApplication.processEvents()
    asked = len(fake_lookup.requests)
    assert tab.status.label.text() == OFF_TEXT and not tab.search_button.isEnabled()
    assert session.metadata(job_id).lookup is LookupState.FOUND
    assert tab.fields["album"].text() == "Blaue Stunde"
    session.search_again(job_id)
    QApplication.processEvents()
    assert len(fake_lookup.requests) == asked

    # On once more: files that had their search are not searched again.
    window.online_switch.click()
    QApplication.processEvents()
    assert len(fake_lookup.requests) == asked
    assert tab.status.label.text() == STATUS_TEXTS[LookupState.FOUND]

    # The next start remembers the switch.
    window.online_switch.click()
    again = make_window(ini(tmp_path))
    assert not again.session.online_search and not again.online_switch.isChecked()


def test_the_switch_sits_in_the_footer_only(make_window: Callable[..., MainWindow]) -> None:
    window = make_window()
    tab = window.metadata_tab

    assert tab.findChildren(Switch) == [], "no second switch in the tab"
    footer = window.main_button.parentWidget()
    assert window.online_switch.parentWidget() is footer
    assert window.online_label.parentWidget() is footer
    assert window.online_label.text() == "ONLINE-SUCHE"
    assert window.online_label.font() == window.local_note.font(), "mono, as the note"
    assert window.online_switch.toolTip() == window.online_label.toolTip() != ""

    # Left to right: note, switch, its label, then a gap up to the target pill.
    note, switch, label = window.local_note, window.online_switch, window.online_label
    assert note.geometry().right() < switch.geometry().left()
    assert switch.geometry().right() < label.geometry().left()
    assert label.geometry().right() < window.target_button.geometry().left()
    assert abs(switch.geometry().center().y() - note.geometry().center().y()) <= 1


def test_switch_works_without_a_file(make_window: Callable[..., MainWindow]) -> None:
    window = make_window()
    tab = window.metadata_tab
    show_metadata(window)

    assert window.online_switch.isEnabled() and not tab.search_button.isEnabled()
    window.online_switch.click()
    assert window.session.online_search and tab.online_search()
    assert tab.status.label.text() == "", "nothing to say without a file"
    window.set_online_search(False)
    assert not window.online_switch.isChecked() and not window.session.online_search


def test_widest_footer_has_no_overlap(
    make_window: Callable[..., MainWindow], tmp_path: Path
) -> None:
    """A long target folder and a two-digit count at the minimum width: the 150 % case
    is covered by the screenshots (tests/gui/test_window.py)."""
    window = make_window()
    folder = tmp_path / "Konvertiert für die lange Autofahrt am Wochenende"
    folder.mkdir()
    window.set_target_folder(folder)
    window.online_switch.click()
    window.main_button.setText(files_text(99))
    QApplication.processEvents()

    assert window.width() == 1200
    assert footer_problems(window) == []
    assert layout_problems(window) == []
