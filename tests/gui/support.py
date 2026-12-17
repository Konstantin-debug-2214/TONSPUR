"""Helpers shared by the GUI tests and the screenshot script."""

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from PySide6.QtCore import QEvent, QIODevice, QObject, QPoint, QPointF, QRect, Qt, Signal
from PySide6.QtGui import QAction, QMouseEvent
from PySide6.QtMultimedia import QAudio, QAudioFormat
from PySide6.QtTest import QTest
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


def _describe_condition(condition: Callable[[], bool]) -> str:
    """Where the condition was written, so a failure in CI names the very wait."""
    code = getattr(condition, "__code__", None)
    name = getattr(condition, "__qualname__", repr(condition))
    if code is None:
        return name
    return f"{name} ({Path(code.co_filename).name}:{code.co_firstlineno})"


def wait_until(condition: Callable[[], bool], timeout: float = 60.0) -> None:
    """Process Qt events until ``condition`` holds; fail after ``timeout`` seconds.

    The limit only matters when something is wrong: a test that passes returns as soon
    as the condition holds. It is generous because on a busy machine (all xdist
    workers, a build, a virus scanner) analysing or converting even a short file can
    take many times longer than usual; 20 s made tests fail now and then."""
    app = QApplication.instance()
    assert app is not None
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out waiting for the GUI: {_describe_condition(condition)}")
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


def drag(widget: QWidget, start: QPoint, end: QPoint) -> None:
    """Press at ``start``, move to ``end`` in small steps and release."""
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, pos=start)
    steps = 12
    for step in range(1, steps + 1):
        point = QPointF(start) + (QPointF(end) - QPointF(start)) * step / steps
        move = QMouseEvent(
            QEvent.Type.MouseMove,
            point,
            widget.mapToGlobal(point),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(widget, move)
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=end)
    QApplication.processEvents()


class FakeSink(QObject):
    """Stands in for QAudioSink: nothing is heard, and time only passes in advance()."""

    stateChanged = Signal(object)  # noqa: N815

    def __init__(self, audio_format: QAudioFormat) -> None:
        super().__init__()
        self.format = audio_format
        self.device: QIODevice | None = None
        self.played = bytearray()
        self._state = QAudio.State.StoppedState

    def start(self, device: QIODevice) -> None:
        self.device = device
        self._set_state(QAudio.State.ActiveState)

    def stop(self) -> None:
        self._set_state(QAudio.State.StoppedState)

    def state(self) -> QAudio.State:
        return self._state

    def processedUSecs(self) -> int:  # noqa: N802
        frames = len(self.played) // self.format.bytesPerFrame()
        return round(frames / self.format.sampleRate() * 1_000_000)

    def advance(self, seconds: float) -> None:
        """Play ``seconds`` of what the device delivers; less if it runs out."""
        assert self.device is not None and self._state == QAudio.State.ActiveState
        wanted = round(seconds * self.format.sampleRate()) * self.format.bytesPerFrame()
        data = self.device.read(wanted).data()
        self.played += data
        if len(data) < wanted:
            self._set_state(QAudio.State.IdleState)

    def _set_state(self, state: QAudio.State) -> None:
        if state != self._state:
            self._state = state
            self.stateChanged.emit(state)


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


FOOTER_GAP = 8
"""Least room between two neighbours in the footer."""


def footer_problems(window: Any) -> list[str]:
    """Everything in the footer of the MainWindow ``window`` that overlaps or touches its
    neighbour: note, switch, its label, target pill and main button, left to right."""
    parts = {
        "note": window.local_note,
        "switch": window.online_switch,
        "switch label": window.online_label,
        "target": window.target_button,
        "main button": window.main_button,
    }
    problems = []
    names = list(parts)
    for left, right in zip(names, names[1:], strict=False):
        end = parts[left].geometry().right()
        start = parts[right].geometry().left()
        if start - end - 1 < FOOTER_GAP:
            problems.append(f"footer: {left} ends at {end}, {right} starts at {start}")
    for name, widget in parts.items():
        text = widget.text() if isinstance(widget, QLabel) else None
        if text is not None and widget.fontMetrics().horizontalAdvance(text) > widget.width():
            problems.append(f"footer: {name} is cut off")
    return problems


def visible_texts(window: Any) -> list[str]:
    """Every text the MainWindow ``window`` shows, offers as a tooltip or in a menu, also
    the texts of the widgets that draw them themselves. What was typed into a field is
    left out; file names are in, they come from the files."""
    texts: list[str] = []
    for widget in [window, *window.findChildren(QWidget)]:
        if isinstance(widget, QLineEdit):
            texts.append(widget.placeholderText())
        elif callable(text := getattr(widget, "text", None)):
            texts.append(text())
        texts.append(widget.toolTip())
    texts += [action.text() for action in window.findChildren(QAction)]
    texts += window.tab_bar._titles
    rows = window.queue_panel.list.rows
    for index in range(rows.row_count()):
        texts += [rows.status_text(index), rows.tooltip_text(index)]
    texts.append(window.waveform.message())
    texts += [part.text for part in window.timeline.texts().values()]
    return [text for text in texts if text]
