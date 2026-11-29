"""The switch "Online-Suche": off, the window opens no network connection at all."""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from support import FakeLookup, layout_problems, wait_until

from network_guard import NetworkGuard
from tonspur.core import lookup
from tonspur.core.jobs import JobState
from tonspur.gui.metadata_tab import ONLINE_SEARCH, STATUS_TEXTS
from tonspur.gui.session import LookupState, Session
from tonspur.gui.settings import load_online_search
from tonspur.gui.window import MainWindow

OFF_TEXT = "Online-Suche ausgeschaltet"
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


@pytest.mark.ffmpeg
def test_switched_off_the_window_opens_no_connection(
    guard: NetworkGuard,
    make_window: Callable[..., MainWindow],
    make_audio: Callable[..., Path],
    tmp_path: Path,
) -> None:
    settings = ini(tmp_path)
    settings.setValue("online/search", False)
    window = make_window(settings)
    session, tab = window.session, window.metadata_tab
    assert not session.online_search and not tab.online_switch.isChecked()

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


@pytest.mark.ffmpeg
def test_switched_on_the_search_goes_to_musicbrainz(
    guard: NetworkGuard, make_window: Callable[..., MainWindow], make_audio: Callable[..., Path]
) -> None:
    """The control: the guard does see the requests of the online search."""
    window = make_window()
    assert window.session.online_search, "on by default"

    (job_id,) = window.add_files([make_audio("Nachtfahrt.mp3", duration=2.0, tags=TAGS)])
    wait_until(lambda: window.session.metadata(job_id).lookup is LookupState.UNAVAILABLE)

    assert guard.hosts() == {"musicbrainz.org"}


@pytest.mark.ffmpeg
def test_switch_stops_and_resumes_the_search(
    fake_lookup: FakeLookup,
    make_window: Callable[..., MainWindow],
    make_audio: Callable[..., Path],
    tmp_path: Path,
) -> None:
    settings = ini(tmp_path)
    window = make_window(settings)
    session, tab = window.session, window.metadata_tab
    show_metadata(window)
    assert tab.online_switch.isChecked() and tab.online_label.text() == ONLINE_SEARCH

    tab.online_switch.click()  # off, before the file has been read
    assert not session.online_search and load_online_search(ini(tmp_path)) is False
    (job_id,) = window.add_files([make_audio("Nachtfahrt.mp3", duration=2.0, tags=TAGS)])
    wait_until(lambda: session.metadata(job_id).lookup is LookupState.OFF)
    assert fake_lookup.requests == []
    assert tab.status.label.text() == OFF_TEXT and not tab.search_button.isEnabled()
    assert layout_problems(window) == []

    tab.online_switch.click()  # on again: the file that was left out is searched now
    assert load_online_search(ini(tmp_path)) is True
    wait_until(lambda: session.metadata(job_id).lookup is LookupState.FOUND)
    assert fake_lookup.requests, "searched"
    assert tab.status.label.text() == STATUS_TEXTS[LookupState.FOUND]
    assert tab.search_button.isEnabled()

    # Off again: what was found stays, the status says that nothing is searched.
    tab.online_switch.click()
    asked = len(fake_lookup.requests)
    assert tab.status.label.text() == OFF_TEXT and not tab.search_button.isEnabled()
    assert session.metadata(job_id).lookup is LookupState.FOUND
    assert tab.fields["album"].text() == "Blaue Stunde"
    session.search_again(job_id)
    QApplication.processEvents()
    assert len(fake_lookup.requests) == asked

    # The next start remembers it.
    again = make_window(ini(tmp_path))
    assert not again.session.online_search and not again.metadata_tab.online_switch.isChecked()


def test_switch_works_without_a_file(make_window: Callable[..., MainWindow]) -> None:
    window = make_window()
    tab = window.metadata_tab
    show_metadata(window)

    assert tab.online_switch.isEnabled() and not tab.search_button.isEnabled()
    tab.online_switch.click()
    assert not window.session.online_search
    assert tab.status.label.text() == "", "nothing to say without a file"
    window.set_online_search(True)
    assert tab.online_switch.isChecked() and window.session.online_search
