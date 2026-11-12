"""Fixtures of the GUI tests: one QApplication without a visible window, a faked
online search and the main window."""

import os
from collections.abc import Iterator

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from support import FakeLookup  # noqa: E402

from tonspur.core import lookup  # noqa: E402
from tonspur.gui.app import prepare  # noqa: E402
from tonspur.gui.session import Session  # noqa: E402
from tonspur.gui.window import MainWindow  # noqa: E402


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    prepare(app)
    return app


@pytest.fixture
def fake_lookup(monkeypatch: pytest.MonkeyPatch) -> FakeLookup:
    """MusicBrainz and the Cover Art Archive answer from memory; it knows "Nachtfahrt"."""
    fake = FakeLookup()
    fake.add_recording("Stadtlicht", "Nachtfahrt", "Blaue Stunde", "2011")
    monkeypatch.setattr(lookup, "_default_service", fake.service)
    return fake


@pytest.fixture
def window(qapp: QApplication, fake_lookup: FakeLookup) -> Iterator[MainWindow]:
    main_window = MainWindow(Session(max_workers=2))
    main_window.show()
    qapp.processEvents()
    yield main_window
    main_window.close()
    qapp.processEvents()
