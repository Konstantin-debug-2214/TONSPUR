"""Right column around the waveform: the file header above it and the tab bar below
(docs/design.md, "Aufbau"). The waveform and the timeline are in waveform_view.py."""

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QWidget

from tonspur.core.i18n import N_, _
from tonspur.core.timecode import format_time
from tonspur.gui import theme
from tonspur.gui.theme import Text
from tonspur.gui.waveform_view import UNKNOWN_DURATION
from tonspur.gui.widgets import ElidedLabel, Icon, Label, RoundButton, text_width, translated

# Only marked; translated where they are shown (tonspur.core.i18n).
NO_FILE = N_("Keine Datei gewählt")
PLAY_TIP = N_("Vorschau abspielen (Leertaste)")
RESTART_TIP = N_("Zum Anfang springen und abspielen (Pos1)")
STOP_TIP = N_("Vorschau anhalten (Leertaste)")
RENDERING_TIP = N_("Vorschau wird berechnet … (Klick bricht ab)")


def _duration_text(duration: float | None) -> str:
    return format_time(duration) if duration is not None else UNKNOWN_DURATION


class FileHeader(QWidget):
    """Restart and play button, file name and duration of the selected file."""

    def __init__(self) -> None:
        super().__init__()
        self.restart_button = translated(
            RoundButton(size=theme.PLAY_BUTTON, icon=Icon.RESTART), tip=RESTART_TIP
        )
        self.play_button = RoundButton(size=theme.PLAY_BUTTON, icon=Icon.PLAY)
        self.play_button.setToolTip(_(PLAY_TIP))
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addWidget(self.restart_button)
        buttons.addWidget(self.play_button)
        self.name = ElidedLabel(_(NO_FILE), Text.FILE_NAME)
        self.duration = Label(UNKNOWN_DURATION, Text.TIME, "muted")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addLayout(buttons)
        layout.addWidget(self.name, 1)
        layout.addWidget(self.duration)
        self.setFixedHeight(theme.SECTION_HEAD_HEIGHT)
        self.set_file(None, None)

    def set_file(self, name: str | None, duration: float | None) -> None:
        self.name.setFullText(name if name is not None else _(NO_FILE))
        self.duration.setText(_duration_text(duration) if name is not None else UNKNOWN_DURATION)
        playable = name is not None and duration is not None
        self.play_button.setEnabled(playable)
        self.restart_button.setEnabled(playable)

    def set_playback(self, *, playing: bool, rendering: bool = False) -> None:
        """Show on the button what a click does next: play, stop, or cancel while the
        preview is still being rendered."""
        if rendering:
            self.play_button.set_icon(Icon.DOTS, animated=True)
            self.play_button.setToolTip(_(RENDERING_TIP))
        elif playing:
            self.play_button.set_icon(Icon.STOP)
            self.play_button.setToolTip(_(STOP_TIP))
        else:
            self.play_button.set_icon(Icon.PLAY)
            self.play_button.setToolTip(_(PLAY_TIP))


class TabBar(QWidget):
    """Tab titles on a hairline; the current one is bold with an accent underline."""

    currentChanged = Signal(int)  # noqa: N815

    _GAP = 28
    _HEIGHT = 34
    _UNDERLINE = 2

    def __init__(self, titles: list[str]) -> None:
        """``titles`` are German, marked with N_; shown in the current language."""
        super().__init__()
        self._sources = titles
        self._titles = [_(title) for title in titles]
        self._current = 0
        self.setFixedHeight(self._HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def retranslate(self) -> None:
        """Show the titles in the current language."""
        self._titles = [_(title) for title in self._sources]
        self.updateGeometry()
        self.update()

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
