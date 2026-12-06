"""Small building blocks of the GUI, most of them drawn with QPainter
(docs/design.md, "Bedienelemente allgemein"). All colours and sizes come from theme."""

import math
from enum import Enum

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFontMetricsF,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import QAbstractButton, QFrame, QLabel, QLineEdit, QSizePolicy, QWidget

from tonspur.core.i18n import N_, _
from tonspur.gui import theme
from tonspur.gui.theme import Text

# --- Helpers -----------------------------------------------------------------


def set_tone(widget: QWidget, tone: str) -> None:
    """Text colour of a label by name (theme.TONES)."""
    if widget.property("tone") != tone:
        widget.setProperty("tone", tone)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def text_width(style: Text, text: str) -> int:
    return math.ceil(QFontMetricsF(theme.font(style)).horizontalAdvance(text))


# --- Texts that follow the language ------------------------------------------

_TEXT = "tonspur_text"
_TIP = "tonspur_tip"
_PLACEHOLDER = "tonspur_placeholder"


def translated[W: QWidget](
    widget: W, text: str | None = None, *, tip: str | None = None, placeholder: str | None = None
) -> W:
    """Show ``text``, ``tip`` (tooltip) and ``placeholder`` (of a text field) on
    ``widget`` in the current language, and again in the new one after every change of
    language (``retranslate``). The texts are German, marked with ``N_``. For texts that
    stay as they are while the window is open; those that change with the state are set
    anew by their owner."""
    for key, value in ((_TEXT, text), (_TIP, tip), (_PLACEHOLDER, placeholder)):
        if value is not None:
            widget.setProperty(key, value)
    _show_translation(widget)
    return widget


def _show_translation(widget: QWidget) -> None:
    text, tip, placeholder = (widget.property(key) for key in (_TEXT, _TIP, _PLACEHOLDER))
    if isinstance(text, str):
        widget.setText(_(text))  # type: ignore[attr-defined]
    if isinstance(tip, str):
        widget.setToolTip(_(tip))
    if isinstance(placeholder, str) and isinstance(widget, QLineEdit):
        widget.setPlaceholderText(_(placeholder))


def retranslate(root: QWidget) -> None:
    """Show every text set with ``translated`` in ``root`` and below it in the current
    language, and repaint everything, for the widgets that draw their texts themselves."""
    for widget in [root, *root.findChildren(QWidget)]:
        _show_translation(widget)
        widget.updateGeometry()
        widget.update()


def _painter(widget: QWidget) -> QPainter:
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    if not widget.isEnabled():
        painter.setOpacity(theme.DISABLED_OPACITY)
    return painter


def _pen(value: str | QColor, width: float = 1.0) -> QPen:
    pen = QPen(QColor(value), width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def _pill(painter: QPainter, rect: QRectF, fill: str | QColor, border: str | None) -> None:
    """Rounded shape with a hairline border drawn inside ``rect``."""
    inner = rect.adjusted(0.5, 0.5, -0.5, -0.5)
    radius = inner.height() / 2
    painter.setPen(_pen(border) if border else Qt.PenStyle.NoPen)
    painter.setBrush(QColor(fill))
    painter.drawRoundedRect(inner, radius, radius)


class Icon(Enum):
    CHECK = "check"
    PLAY = "play"
    STOP = "stop"
    RESTART = "restart"
    DOTS = "dots"
    ALERT = "alert"
    REFRESH = "refresh"
    SCISSORS = "scissors"
    GEAR = "gear"


BOUNCE_INTERVAL_MS = 50
BOUNCE_STEPS = 20  # one round of the hopping dots takes about a second
_BOUNCE_HEIGHT = 2.2
_BOUNCE_SHARE = 0.4  # of a round is one hop; the dots start a fifth apart


def dot_lift(phase: int, index: int) -> float:
    """How far dot ``index`` (0 to 2) is lifted at ``phase`` of a round, in pixels.
    The three hop one after the other, then all rest for a moment."""
    progress = (phase % BOUNCE_STEPS) / BOUNCE_STEPS - index * 0.2
    if not 0.0 < progress < _BOUNCE_SHARE:
        return 0.0
    return _BOUNCE_HEIGHT * math.sin(math.pi * progress / _BOUNCE_SHARE)


def draw_dots(
    painter: QPainter, center: QPointF, color: str, size: float = 12, phase: int | None = None
) -> None:
    """Three dots. At rest (``phase`` None) they mean "waiting"; hopping, "working"."""
    painter.save()
    painter.translate(center)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    for index, offset in enumerate((-0.75, 0.0, 0.75)):
        lift = dot_lift(phase, index) if phase is not None else 0.0
        painter.drawEllipse(QPointF(offset * size / 2, -lift), 1.1, 1.1)
    painter.restore()


def draw_icon(painter: QPainter, icon: Icon, center: QPointF, color: str, size: float = 12) -> None:
    """Draw ``icon`` centred on ``center`` within a square of ``size`` pixels."""
    painter.save()
    painter.translate(center)
    half = size / 2
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(_pen(color, 1.5))
    match icon:
        case Icon.CHECK:
            path = QPainterPath(QPointF(-half * 0.8, 0.05 * half))
            path.lineTo(-half * 0.2, half * 0.65)
            path.lineTo(half * 0.8, -half * 0.75)
            painter.drawPath(path)
        case Icon.PLAY:
            path = QPainterPath(QPointF(-half * 0.65, -half * 0.85))
            path.lineTo(half * 0.85, 0)
            path.lineTo(-half * 0.65, half * 0.85)
            path.closeSubpath()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawPath(path)
        case Icon.RESTART:
            # A bar and a triangle pointing at it: back to the beginning.
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(
                QRectF(-half * 0.85, -half * 0.8, half * 0.32, half * 1.6), 1, 1
            )
            path = QPainterPath(QPointF(half * 0.85, -half * 0.85))
            path.lineTo(-half * 0.4, 0)
            path.lineTo(half * 0.85, half * 0.85)
            path.closeSubpath()
            painter.drawPath(path)
        case Icon.STOP:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            side = half * 1.5
            painter.drawRoundedRect(QRectF(-side / 2, -side / 2, side, side), 1.5, 1.5)
        case Icon.DOTS:
            painter.restore()
            draw_dots(painter, center, color, size)
            return
        case Icon.ALERT:
            painter.setPen(_pen(color, 1.8))
            painter.drawLine(QPointF(0, -half * 0.8), QPointF(0, half * 0.2))
            painter.drawPoint(QPointF(0, half * 0.8))
        case Icon.REFRESH:
            radius = half * 0.72
            box = QRectF(-radius, -radius, 2 * radius, 2 * radius)
            painter.drawArc(box, 50 * 16, 280 * 16)
            tip = QPointF(radius * math.cos(math.radians(50)), -radius * math.sin(math.radians(50)))
            painter.drawLine(tip, tip + QPointF(-half * 0.55, -half * 0.05))
            painter.drawLine(tip, tip + QPointF(half * 0.05, -half * 0.55))
        case Icon.SCISSORS:
            # Two rings on the left, the blades cross and open to the right.
            ring = half * 0.3
            painter.setPen(_pen(color, 1.3))
            for side in (-1, 1):
                centre = QPointF(-half * 0.6, side * half * 0.55)
                painter.drawEllipse(centre, ring, ring)
                painter.drawLine(
                    centre + QPointF(ring * 0.8, -side * ring * 0.6),
                    QPointF(half * 0.95, -side * half * 0.6),
                )
        case Icon.GEAR:
            # A wheel with eight teeth and a hole: the settings.
            teeth, outer, inner, hole = 8, half, half * 0.72, half * 0.3
            wheel = QPainterPath()
            for index in range(teeth * 4):
                # Each tooth: two points on the outer circle, then two on the inner one.
                angle = math.tau * (index - 0.5) / (teeth * 4)
                radius = outer if index % 4 in (0, 1) else inner
                point = QPointF(radius * math.cos(angle), radius * math.sin(angle))
                if index == 0:
                    wheel.moveTo(point)
                else:
                    wheel.lineTo(point)
            wheel.closeSubpath()
            wheel.addEllipse(QPointF(0, 0), hole, hole)  # odd-even fill: a hole
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawPath(wheel)
    painter.restore()


# --- Labels and lines --------------------------------------------------------


class Label(QLabel):
    """Text in one of the theme's text styles and tones."""

    def __init__(self, text: str = "", style: Text = Text.BODY, tone: str = "ink") -> None:
        super().__init__(text)
        self.setFont(theme.font(style))
        self.setProperty("tone", tone)


class ElidedLabel(Label):
    """A single line that is shortened with "…" instead of demanding its full width."""

    def __init__(self, text: str = "", style: Text = Text.BODY, tone: str = "ink") -> None:
        super().__init__("", style, tone)
        self._full_text = text
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setFullText(text)

    def fullText(self) -> str:  # noqa: N802 (Qt naming)
        return self._full_text

    def setFullText(self, text: str) -> None:  # noqa: N802
        self._full_text = text
        self.setToolTip(text)
        self._update_text()

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._update_text()

    def _update_text(self) -> None:
        metrics = self.fontMetrics()
        elided = metrics.elidedText(self._full_text, Qt.TextElideMode.ElideMiddle, self.width())
        if elided != self.text():
            self.setText(elided)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, super().minimumSizeHint().height())


class Separator(QFrame):
    """A hairline in the line colour."""

    def __init__(self, orientation: Qt.Orientation = Qt.Orientation.Horizontal) -> None:
        super().__init__()
        self.setProperty("role", "separator")
        if orientation is Qt.Orientation.Horizontal:
            self.setFixedHeight(1)
        else:
            self.setFixedWidth(1)


# --- Pills -------------------------------------------------------------------

_PILL_PADDING = 16
_SMALL_PILL_PADDING = 11


class Badge(QWidget):
    """A small pill that only shows something: the file count or a hint."""

    class Kind(Enum):
        COUNT = "count"  # white, line border, accent number
        HINT = "hint"  # border and text in accent

    def __init__(self, text: str = "", kind: "Badge.Kind" = Kind.HINT) -> None:
        super().__init__()
        self._text = text
        self._kind = kind
        self._style = Text.COUNT if kind is Badge.Kind.COUNT else Text.SMALL
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def text(self) -> str:
        return self._text

    def setText(self, text: str) -> None:  # noqa: N802
        if text != self._text:
            self._text = text
            self.updateGeometry()
            self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        padding = 9 if self._kind is Badge.Kind.COUNT else _SMALL_PILL_PADDING
        width = text_width(self._style, self._text) + 2 * padding
        return QSize(max(width, theme.SMALL_PILL_HEIGHT), theme.SMALL_PILL_HEIGHT)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = _painter(self)
        border = theme.LINE if self._kind is Badge.Kind.COUNT else theme.ACCENT
        _pill(painter, QRectF(self.rect()), theme.SURFACE, border)
        painter.setFont(theme.font(self._style))
        painter.setPen(QColor(theme.ACCENT))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._text)


class StatusPill(QWidget):
    """Status of the queue: a coloured dot, pulsing while something runs, and the
    status as text."""

    _DOT = 7
    _GAP = 7
    _PULSE_INTERVAL_MS = 60
    _PULSE_STEPS = 24

    def __init__(self) -> None:
        super().__init__()
        self._text = ""
        self._color = theme.OK
        self._phase = 0
        self._timer = QTimer(self)
        self._timer.setInterval(self._PULSE_INTERVAL_MS)
        self._timer.timeout.connect(self._advance)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def text(self) -> str:
        return self._text

    def dotColor(self) -> str:  # noqa: N802
        return self._color

    def isPulsing(self) -> bool:  # noqa: N802
        return self._timer.isActive()

    def setStatus(self, text: str, color: str, *, pulsing: bool) -> None:  # noqa: N802
        self._text, self._color = text, color
        if pulsing != self._timer.isActive():
            self._phase = 0
            if pulsing:
                self._timer.start()
            else:
                self._timer.stop()
        self.updateGeometry()
        self.update()

    def _advance(self) -> None:
        self._phase = (self._phase + 1) % self._PULSE_STEPS
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        width = 2 * _SMALL_PILL_PADDING + self._DOT + self._GAP
        return QSize(width + text_width(Text.HEADING, self._text), theme.SMALL_PILL_HEIGHT)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = _painter(self)
        _pill(painter, QRectF(self.rect()), theme.SURFACE, theme.LINE)
        center = QPointF(_SMALL_PILL_PADDING + self._DOT / 2, self.height() / 2)
        strength = 1.0
        if self._timer.isActive():
            strength = 0.35 + 0.65 * (
                0.5 + 0.5 * math.cos(math.tau * self._phase / self._PULSE_STEPS)
            )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.color(self._color, 0.22 * strength))
        painter.drawEllipse(center, self._DOT / 2 + 2.5, self._DOT / 2 + 2.5)
        painter.setBrush(theme.color(self._color, strength))
        painter.drawEllipse(center, self._DOT / 2, self._DOT / 2)
        painter.setFont(theme.font(Text.HEADING))
        painter.setPen(QColor(theme.MUTED))
        left = _SMALL_PILL_PADDING + self._DOT + self._GAP
        painter.drawText(
            self.rect().adjusted(left, 0, 0, 0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            self._text,
        )


class _Button(QAbstractButton):
    def __init__(self, text: str = "") -> None:
        super().__init__()
        self.setText(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()


class PillButton(_Button):
    """A pill-shaped button.

    CHOICE is one of several options (accent-filled while checked), ACTION a small
    accent-filled command, MAIN the main action in the footer, QUIET an outlined
    pill labelled like a heading that shows a setting and opens its choices.
    """

    class Kind(Enum):
        CHOICE = "choice"
        ACTION = "action"
        MAIN = "main"
        QUIET = "quiet"

    def __init__(self, text: str, kind: "PillButton.Kind" = Kind.CHOICE, icon: Icon | None = None):
        super().__init__(text)
        self._kind = kind
        self._icon = icon
        self.setCheckable(kind is PillButton.Kind.CHOICE)

    def setText(self, text: str) -> None:  # noqa: N802
        super().setText(text)
        self.updateGeometry()

    def _metrics(self) -> tuple[Text, int, int]:
        """Text style, height and horizontal padding."""
        match self._kind:
            case PillButton.Kind.CHOICE:
                return Text.PILL_ACTIVE, theme.PILL_HEIGHT, _PILL_PADDING
            case PillButton.Kind.ACTION:
                return Text.ACTION, 32, _PILL_PADDING
            case PillButton.Kind.MAIN:
                return Text.MAIN_BUTTON, theme.MAIN_BUTTON_HEIGHT, 22
            case PillButton.Kind.QUIET:
                return Text.HEADING, theme.QUIET_PILL_HEIGHT, 14

    def sizeHint(self) -> QSize:  # noqa: N802
        # Measured with the bold style, so checking a pill does not change its width.
        style, height, padding = self._metrics()
        width = text_width(style, self.text()) + 2 * padding
        if self._icon is not None:
            width += 20
        return QSize(width, height)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = _painter(self)
        style, _, padding = self._metrics()
        quiet = self._kind is PillButton.Kind.QUIET
        filled = not quiet and (self._kind is not PillButton.Kind.CHOICE or self.isChecked())
        if filled:
            _pill(painter, QRectF(self.rect()), theme.ACCENT, None)
        else:
            _pill(painter, QRectF(self.rect()), theme.SURFACE, theme.LINE)
            if not quiet:
                style = Text.PILL
        if self.isDown():
            _pill(painter, QRectF(self.rect()), theme.color(theme.INK, 0.08), None)
        ink = theme.SURFACE if filled else theme.MUTED if quiet else theme.INK
        rect = self.rect()
        if self._icon is not None:
            draw_icon(painter, self._icon, QPointF(padding + 6, self.height() / 2), ink, 13)
            rect = rect.adjusted(20, 0, 0, 0)
        painter.setFont(theme.font(style))
        painter.setPen(QColor(ink))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.text())


class RoundButton(_Button):
    """A circular button with a short text or an icon; accent-filled while checked.
    The icon is drawn in ``icon_color`` (a theme colour), by default in the accent."""

    def __init__(
        self,
        text: str = "",
        *,
        size: int,
        style: Text = Text.PILL,
        icon: Icon | None = None,
        icon_color: str = theme.ACCENT,
        checkable: bool = False,
    ) -> None:
        super().__init__(text)
        self._size, self._style, self._icon = size, style, icon
        self._icon_color = icon_color
        self.setCheckable(checkable)
        self._phase = 0
        self._timer = QTimer(self)
        self._timer.setInterval(BOUNCE_INTERVAL_MS)
        self._timer.timeout.connect(self._advance)

    def icon_shown(self) -> Icon | None:
        return self._icon

    def is_animating(self) -> bool:
        return self._timer.isActive()

    def phase(self) -> int:
        return self._phase

    def set_icon(self, icon: Icon, *, animated: bool = False) -> None:
        """``animated`` lets the dots hop: the button is working on something."""
        animated = animated and icon is Icon.DOTS
        if animated != self._timer.isActive():
            self._phase = 0
            if animated:
                self._timer.start()
            else:
                self._timer.stop()
            self.update()
        if icon is not self._icon:
            self._icon = icon
            self.update()

    def _advance(self) -> None:
        self._phase = (self._phase + 1) % BOUNCE_STEPS
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self._size, self._size)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = _painter(self)
        checked = self.isChecked()
        _pill(
            painter,
            QRectF(self.rect()),
            theme.ACCENT if checked else theme.SURFACE,
            None if checked else theme.LINE,
        )
        if self.isDown() and not checked:
            _pill(painter, QRectF(self.rect()), theme.color(theme.INK, 0.06), None)
        if self._icon is not None:
            # The triangle looks centred only when it sits a little to the right.
            nudge = 1 if self._icon is Icon.PLAY else 0
            center = QPointF(self.width() / 2 + nudge, self.height() / 2)
            color = theme.SURFACE if checked else self._icon_color
            if self._timer.isActive():
                draw_dots(painter, center, color, 12, self._phase)
            else:
                draw_icon(painter, self._icon, center, color, 12)
            return
        style = self._style
        if checked and style is Text.PILL:
            style = Text.PILL_ACTIVE
        painter.setFont(theme.font(style))
        painter.setPen(QColor(theme.SURFACE if checked else theme.INK))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text())


class DashedButton(_Button):
    """The "+ Dateien hinzufügen" button: a dashed outline, optionally with an icon
    in front of the text. Paler while disabled."""

    _ICON_SIZE = 14
    _ICON_GAP = 8

    def __init__(self, text: str, icon: Icon | None = None) -> None:
        super().__init__(text)
        self._icon = icon
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def _content_width(self) -> int:
        icon = self._ICON_SIZE + self._ICON_GAP if self._icon is not None else 0
        return text_width(Text.ROW, self.text()) + icon

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self._content_width() + 32, theme.ADD_BUTTON_HEIGHT)

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802
        if event.type() is QEvent.Type.EnabledChange:
            self.setCursor(
                Qt.CursorShape.PointingHandCursor
                if self.isEnabled()
                else Qt.CursorShape.ArrowCursor
            )
            self.update()
        super().changeEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = _painter(self)
        pen = _pen(theme.BAR_OFF, 1.2)
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        pen.setDashPattern([4, 3])
        painter.setPen(pen)
        painter.setBrush(QColor(theme.RECESS) if self.isDown() else QColor(theme.SURFACE))
        box = QRectF(self.rect()).adjusted(0.6, 0.6, -0.6, -0.6)
        painter.drawRoundedRect(box, theme.RADIUS_SMALL, theme.RADIUS_SMALL)
        color = theme.MUTED if self.isEnabled() else theme.BAR_OFF
        area = QRectF(self.rect())
        if self._icon is not None:
            left = (self.width() - self._content_width()) / 2
            centre = QPointF(left + self._ICON_SIZE / 2, self.height() / 2)
            draw_icon(painter, self._icon, centre, color, self._ICON_SIZE)
            area.setLeft(left + self._ICON_SIZE + self._ICON_GAP)
            area.setWidth(text_width(Text.ROW, self.text()) + 1)
        painter.setFont(theme.font(Text.ROW))
        painter.setPen(QColor(color))
        painter.drawText(area, Qt.AlignmentFlag.AlignCenter, self.text())


class Switch(_Button):
    """An on/off switch."""

    def __init__(self) -> None:
        super().__init__()
        self.setCheckable(True)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(theme.SWITCH_WIDTH, theme.SWITCH_HEIGHT)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = _painter(self)
        on = self.isChecked()
        _pill(
            painter,
            QRectF(self.rect()),
            theme.ACCENT_SOFT if on else theme.SURFACE,
            theme.ACCENT if on else theme.LINE,
        )
        radius = self.height() / 2 - 4
        x = self.width() - self.height() / 2 if on else self.height() / 2
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.ACCENT if on else theme.BAR_OFF))
        painter.drawEllipse(QPointF(x, self.height() / 2), radius, radius)


# --- Tempo dial --------------------------------------------------------------

TEMPO_MIN = 0.5
TEMPO_MAX = 2.0


class TempoDial(QWidget):
    """Rotary control for the tape effect, 0.50x to 2.00x.

    The scale is logarithmic: the pointer position p in -1..1 gives the tempo 2**p,
    so halving and doubling are equally far from the centre. Around 1.00x the
    pointer snaps in. Drag to the right or up for faster, to the left or down for
    slower, or use the wheel or the arrow keys. A click on the accent-coloured centre
    resets to 1.00x, and so does a double click anywhere.
    """

    tempoChanged = Signal(float)  # noqa: N815

    SWEEP = 135.0
    """Degrees the pointer turns from the centre to either end."""
    DETENT = 0.06
    """Half-width of the snap-in zone around 1.00x, as pointer position."""
    DRAG_PIXELS = 110
    """Drag distance (to the right or up) from the centre to either end."""
    WHEEL_STEP = 0.02
    KEY_STEP = 0.01
    CENTRE_RADIUS = 6
    """Radius of the dot in the middle that resets the tempo."""
    _CENTRE_HIT = 9
    _CLICK_SLACK = 3  # pixels the mouse may move during a click on the centre

    def __init__(self) -> None:
        super().__init__()
        self._tempo = 1.0
        self._drag_origin: tuple[QPointF, float] | None = None  # (mouse, pointer position)
        self._centre_pressed = False
        self.setFixedSize(theme.DIAL_SIZE, theme.DIAL_SIZE)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        translated(
            self, tip=N_("Ziehen, Mausrad oder Pfeiltasten; Klick auf die Mitte setzt zurück")
        )

    def centre(self) -> QPointF:
        """Middle of the knob, where the reset dot is."""
        return QPointF(self.width() / 2, self.height() / 2 + 3)

    def _on_centre(self, point: QPointF) -> bool:
        offset = point - self.centre()
        return math.hypot(offset.x(), offset.y()) <= self._CENTRE_HIT

    # --- Value --------------------------------------------------------------

    def tempo(self) -> float:
        return self._tempo

    def position(self) -> float:
        """Pointer position in -1..1 (0 = 1.00x)."""
        return math.log2(self._tempo)

    def angle(self) -> float:
        """Pointer angle in degrees, clockwise from straight up."""
        return self.position() * self.SWEEP

    def setTempo(self, tempo: float) -> None:  # noqa: N802
        tempo = round(min(max(tempo, TEMPO_MIN), TEMPO_MAX), 2)
        if tempo != self._tempo:
            self._tempo = tempo
            self.update()
            self.tempoChanged.emit(tempo)

    def setPosition(self, position: float, *, snap: bool = True) -> None:  # noqa: N802
        position = min(max(position, -1.0), 1.0)
        if snap and abs(position) < self.DETENT:
            position = 0.0
        self.setTempo(2.0**position)

    def reset(self) -> None:
        self.setTempo(1.0)

    # --- Input --------------------------------------------------------------

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() is Qt.MouseButton.LeftButton:
            self._drag_origin = (event.position(), self.position())
            self._centre_pressed = self._on_centre(event.position())
            self.setFocus(Qt.FocusReason.MouseFocusReason)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag_origin is None:
            over_centre = self._on_centre(event.position())
            self.setCursor(
                Qt.CursorShape.PointingHandCursor if over_centre else Qt.CursorShape.SizeAllCursor
            )
            return
        origin, start_position = self._drag_origin
        moved = event.position() - origin
        if self._centre_pressed and moved.manhattanLength() <= self._CLICK_SLACK:
            return  # still a click on the centre
        self._centre_pressed = False
        # Measured from where the drag began, so the pointer can leave the detent.
        # To the right and up both mean faster; a diagonal drag adds up.
        self.setPosition(start_position + (moved.x() - moved.y()) / self.DRAG_PIXELS)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._centre_pressed and self._on_centre(event.position()):
            self.reset()
        self._drag_origin = None
        self._centre_pressed = False

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._drag_origin = None
        self._centre_pressed = False
        self.reset()

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        notches = event.angleDelta().y() / 120
        if notches:
            self.setPosition(self.position() + notches * self.WHEEL_STEP, snap=False)
            event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        match event.key():
            case Qt.Key.Key_Up | Qt.Key.Key_Right:
                self.setTempo(self._tempo + self.KEY_STEP)
            case Qt.Key.Key_Down | Qt.Key.Key_Left:
                self.setTempo(self._tempo - self.KEY_STEP)
            case Qt.Key.Key_Return | Qt.Key.Key_Enter:
                self.reset()
            case _:
                super().keyPressEvent(event)

    # --- Painting -----------------------------------------------------------

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = _painter(self)
        center = self.centre()
        ring = self.width() / 2 - 6
        knob = ring - 6

        def on_circle(radius: float, degrees: float) -> QPointF:
            radians = math.radians(degrees)
            return center + QPointF(radius * math.sin(radians), -radius * math.cos(radians))

        # Scale: an arc from the slowest to the fastest position, with a foot at each end.
        painter.setPen(_pen(theme.LINE, 3))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        box = QRectF(center.x() - ring, center.y() - ring, 2 * ring, 2 * ring)
        painter.drawArc(box, round((90 + self.SWEEP) * 16), round(-2 * self.SWEEP * 16))
        painter.setPen(_pen(theme.LINE, 2))
        for end in (-self.SWEEP, self.SWEEP):
            painter.drawLine(on_circle(ring, end), on_circle(ring + 5, end))
        # Mark of the detent at 1.00x.
        painter.setPen(_pen(theme.INK, 2))
        painter.drawLine(on_circle(ring + 1, 0), on_circle(ring + 7, 0))

        painter.setPen(_pen(theme.LINE, 1.5))
        painter.setBrush(QColor(theme.SURFACE))
        painter.drawEllipse(center, knob, knob)
        painter.setPen(_pen(theme.ACCENT, 3))
        painter.drawLine(on_circle(knob - 10, self.angle()), on_circle(knob - 3, self.angle()))
        # The centre: always accent, a click on it resets.
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.ACCENT))
        painter.drawEllipse(center, self.CENTRE_RADIUS, self.CENTRE_RADIUS)
        if self.hasFocus():
            painter.setPen(_pen(theme.color(theme.ACCENT, 0.35), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(center, self.CENTRE_RADIUS + 2.5, self.CENTRE_RADIUS + 2.5)
