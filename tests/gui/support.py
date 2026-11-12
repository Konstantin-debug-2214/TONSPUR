"""Helpers shared by the GUI tests and the screenshot script."""

import time
from collections.abc import Callable
from typing import Any

import httpx
from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QApplication,
    QLabel,
    QLineEdit,
    QScrollBar,
    QWidget,
)

from tonspur.core import lookup
from tonspur.gui.widgets import ElidedLabel

RECORDING = "11111111-1111-4111-8111-111111111111"
RELEASE = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
PLAIN_PNG = b"\x89PNG\r\n\x1a\n" + b"kein echtes Bild"


def wait_until(condition: Callable[[], bool], timeout: float = 20.0) -> None:
    """Process Qt events until ``condition`` holds; fail after ``timeout`` seconds."""
    app = QApplication.instance()
    assert app is not None
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting for the GUI")
        app.processEvents()
        time.sleep(0.005)
    app.processEvents()


class FakeLookup:
    """Stands in for MusicBrainz and the Cover Art Archive behind the shared service.

    A recording is found if its title occurs in the search; ``offline`` makes every
    request fail like a missing connection.
    """

    def __init__(self, cover: bytes = PLAIN_PNG) -> None:
        self.cover = cover
        self.offline = False
        self.requests: list[httpx.Request] = []
        self.recordings: list[dict[str, Any]] = []
        self.service = lookup.LookupService(
            transport=httpx.MockTransport(self._handle), sleep=lambda _: None
        )

    def add_recording(self, artist: str, title: str, album: str, year: str) -> None:
        self.recordings.append(
            {
                "id": RECORDING,
                "score": 100,
                "title": title,
                "artist-credit": [{"name": artist}],
                "releases": [
                    {"id": RELEASE, "title": album, "status": "Official", "date": f"{year}-01-01"}
                ],
            }
        )

    def searches(self) -> int:
        return sum(request.url.host == "musicbrainz.org" for request in self.requests)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.offline:
            raise httpx.ConnectError("offline", request=request)
        if request.url.host == "musicbrainz.org":
            query = request.url.params["query"]
            found = [item for item in self.recordings if item["title"].lower() in query]
            return httpx.Response(200, json={"recordings": found})
        return httpx.Response(200, content=self.cover)


def _describe(widget: QWidget) -> str:
    text = getattr(widget, "text", None)
    label = text() if callable(text) else widget.objectName()
    return f"{type(widget).__name__}({label!r})"


def layout_problems(window: QWidget) -> list[str]:
    """Everything that is cut off, squeezed or scrolling in ``window``; empty if fine."""
    problems: list[str] = []
    for widget in window.findChildren(QWidget):
        if not widget.isVisibleTo(window):
            continue
        name = _describe(widget)
        if isinstance(widget, QScrollBar):
            problems.append(f"{name}: scroll bar is visible")
            continue
        parent = widget.parentWidget()
        if parent is not None and isinstance(parent.parentWidget(), QAbstractScrollArea):
            continue  # content of a list that scrolls by design
        area = QRect(widget.mapTo(window, QPoint(0, 0)), widget.size())
        if not window.rect().contains(area):
            problems.append(f"{name}: reaches outside the window ({area})")
        if parent is not None and not parent.rect().contains(widget.geometry()):
            problems.append(f"{name}: cut off by {_describe(parent)}")
        hint = widget.minimumSizeHint()
        if (
            hint.isValid()
            and not isinstance(widget, QLineEdit | QAbstractScrollArea)
            and (widget.width() < hint.width() or widget.height() < hint.height())
        ):
            problems.append(f"{name}: {widget.size()} is smaller than its minimum {hint}")
        if isinstance(widget, QLabel) and not isinstance(widget, ElidedLabel):
            room = widget.contentsRect()
            if widget.wordWrap():
                if widget.heightForWidth(room.width()) > widget.height():
                    problems.append(f"{name}: wrapped text does not fit")
            elif widget.fontMetrics().horizontalAdvance(widget.text()) > room.width():
                problems.append(f"{name}: text does not fit")
    return problems
