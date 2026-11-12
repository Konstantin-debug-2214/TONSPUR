"""Upper part of the right column: file header, waveform box, timeline and the tab
bar (docs/design.md, "Aufbau")."""

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from tonspur.core.timecode import format_time
from tonspur.gui import theme
from tonspur.gui.theme import Text
from tonspur.gui.widgets import ElidedLabel, Icon, Label, RoundButton, text_width

NO_FILE = "Keine Datei gewählt"
UNKNOWN_DURATION = "--:--"


def _duration_text(duration: float | None) -> str:
    return format_time(duration) if duration is not None else UNKNOWN_DURATION


class FileHeader(QWidget):
    """Play button, file name and duration of the selected file."""

    def __init__(self) -> None:
        super().__init__()
        # Playback comes with the preview; until then the button does nothing.
        self.play_button = RoundButton(size=theme.PLAY_BUTTON, icon=Icon.PLAY)
        self.play_button.setToolTip("Vorschau abspielen")
        self.name = ElidedLabel(NO_FILE, Text.FILE_NAME)
        self.duration = Label(UNKNOWN_DURATION, Text.TIME, "muted")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addWidget(self.play_button)
        layout.addWidget(self.name, 1)
        layout.addWidget(self.duration)
        self.setFixedHeight(theme.SECTION_HEAD_HEIGHT)
        self.set_file(None, None)

    def set_file(self, name: str | None, duration: float | None) -> None:
        self.name.setFullText(name if name is not None else NO_FILE)
        self.duration.setText(_duration_text(duration) if name is not None else UNKNOWN_DURATION)
        self.play_button.setEnabled(name is not None)


class WaveformPlaceholder(QFrame):
    """The box the waveform with its trim markers will be drawn in."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("waveform")
        self.setFixedHeight(theme.WAVEFORM_HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout = QVBoxLayout(self)
        layout.addWidget(
            Label("WELLENFORM", Text.HEADING, "faint"), 0, Qt.AlignmentFlag.AlignCenter
        )


class Timeline(QWidget):
    """Start and end time below the waveform; the trim points join them later."""

    def __init__(self) -> None:
        super().__init__()
        self.start = Label("00:00", Text.TIME, "muted")
        self.end = Label(UNKNOWN_DURATION, Text.TIME, "muted")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 0, 2, 0)
        layout.addWidget(self.start)
        layout.addStretch(1)
        layout.addWidget(self.end)

    def set_duration(self, duration: float | None) -> None:
        self.end.setText(_duration_text(duration))


class TabBar(QWidget):
    """Tab titles on a hairline; the current one is bold with an accent underline."""

    currentChanged = Signal(int)  # noqa: N815

    _GAP = 28
    _HEIGHT = 34
    _UNDERLINE = 2

    def __init__(self, titles: list[str]) -> None:
        super().__init__()
        self._titles = titles
        self._current = 0
        self.setFixedHeight(self._HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def currentIndex(self) -> int:  # noqa: N802
        return self._current

    def setCurrentIndex(self, index: int) -> None:  # noqa: N802
        if 0 <= index < len(self._titles) and index != self._current:
            self._current = index
            self.update()
            self.currentChanged.emit(index)

    def tab_rect(self, index: int) -> QRect:
        """Area of a tab title. Widths use the bold style, so tabs keep their place."""
        x = 0
        for title in self._titles[:index]:
            x += text_width(Text.TAB_ACTIVE, title) + self._GAP
        return QRect(x, 0, text_width(Text.TAB_ACTIVE, self._titles[index]), self.height())

    def sizeHint(self) -> QSize:  # noqa: N802
        last = self.tab_rect(len(self._titles) - 1)
        return QSize(last.right() + 1, self._HEIGHT)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        for index in range(len(self._titles)):
            if self.tab_rect(index).adjusted(-8, 0, 8, 0).contains(event.position().toPoint()):
                self.setCurrentIndex(index)
                return

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setPen(QPen(QColor(theme.LINE), 1))
        painter.drawLine(0, self.height() - 1, self.width(), self.height() - 1)
        for index, title in enumerate(self._titles):
            rect = self.tab_rect(index)
            active = index == self._current
            painter.setFont(theme.font(Text.TAB_ACTIVE if active else Text.TAB))
            painter.setPen(QColor(theme.INK if active else theme.MUTED))
            painter.drawText(
                rect.adjusted(0, 0, 0, -8),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                title,
            )
            if active:
                underline = QRect(rect.x(), self.height() - self._UNDERLINE, rect.width(), 2)
                painter.fillRect(underline, QColor(theme.ACCENT))
