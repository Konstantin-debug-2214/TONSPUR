"""The waveform of the selected file with its two trim markers and the playback
position, and the timeline below it (docs/design.md, "Aufbau")."""

import math
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFontMetrics,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from tonspur.core.i18n import N_, _
from tonspur.core.timecode import format_time
from tonspur.core.waveform import Waveform
from tonspur.gui import theme
from tonspur.gui.theme import Text
from tonspur.gui.widgets import text_width

UNKNOWN_DURATION = "--:--"
# Only marked; translated where they are shown (tonspur.core.i18n).
LOADING = N_("WELLENFORM WIRD BERECHNET …")
UNAVAILABLE = N_("KEINE WELLENFORM")
CUT_START_LABEL = N_("Anfang")
CUT_END_LABEL = N_("Ende")

_LABEL_PADDING = 3  # around the time at the playback line
_MIN_SELECTION_SECONDS = 0.1
_MIN_SELECTION_SHARE = 0.01
"""The markers stay at least this share of the file apart."""


def _distance(first: QRectF, second: QRectF) -> float:
    """Shortest distance between two rectangles; 0 if they touch or overlap."""
    across = max(first.left() - second.right(), second.left() - first.right(), 0.0)
    down = max(first.top() - second.bottom(), second.top() - first.bottom(), 0.0)
    return math.hypot(across, down)


def track_x(width: int, duration: float, seconds: float) -> float:
    """Horizontal position of a time within a widget ``width`` pixels wide. The
    waveform and the timeline share it, so times line up with the markers."""
    track = width - 2 * theme.WAVEFORM_INSET
    share = min(max(seconds / duration, 0.0), 1.0) if duration > 0 else 0.0
    return theme.WAVEFORM_INSET + share * track


class WaveformView(QWidget):
    """Bars for the levels of the file, coloured inside the trim and grey outside.

    The two markers are dragged with the mouse; a click anywhere else asks for the
    playback position to move there. All times are seconds of the source file.
    """

    trimChanged = Signal(float, float)  # noqa: N815 (start, end; while dragging)
    seekRequested = Signal(float)  # noqa: N815

    HIT_DISTANCE = 8
    """Pixels around a marker in which a press grabs it."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("waveform")
        self.setFixedHeight(theme.WAVEFORM_HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self._waveform: Waveform | None = None
        self._message = ""
        self._duration: float | None = None
        self._start = 0.0
        self._end = 0.0
        self._position: float | None = None
        self._dragged: int | None = None  # 0 = start marker, 1 = end marker
        self._bars: tuple[int, list[float]] | None = None

    # --- State --------------------------------------------------------------

    def set_file(self, duration: float | None) -> None:
        """Show another file: the whole of it selected, no waveform, no position."""
        self._duration = duration if duration is not None and duration > 0 else None
        self._start, self._end = 0.0, self._duration or 0.0
        self._position = None
        self._dragged = None
        self.set_waveform(None)

    def set_waveform(self, waveform: Waveform | None, message: str = "") -> None:
        """The levels to draw; without them ``message`` is shown in their place."""
        self._waveform, self._message, self._bars = waveform, message, None
        self.update()

    def waveform(self) -> Waveform | None:
        return self._waveform

    def message(self) -> str:
        return self._message if self._waveform is None else ""

    def duration(self) -> float | None:
        return self._duration

    def trim(self) -> tuple[float, float]:
        """Start and end of the selected part in seconds."""
        return self._start, self._end

    def set_trim(self, start: float | None, end: float | None) -> None:
        """Place the markers; None stands for the beginning or the end of the file."""
        duration = self._duration or 0.0
        self._start = min(max(start or 0.0, 0.0), duration)
        self._end = min(max(end if end is not None else duration, self._start), duration)
        self.update()

    def position(self) -> float | None:
        return self._position

    def set_position(self, seconds: float | None) -> None:
        """Where the playback line stands; None hides it."""
        if seconds != self._position:
            self._position = seconds
            self.update()

    # --- Geometry -----------------------------------------------------------

    def x_at(self, seconds: float) -> float:
        return track_x(self.width(), self._duration or 0.0, seconds)

    def time_at(self, x: float) -> float:
        track = self.width() - 2 * theme.WAVEFORM_INSET
        if self._duration is None or track <= 0:
            return 0.0
        share = min(max((x - theme.WAVEFORM_INSET) / track, 0.0), 1.0)
        return share * self._duration

    def position_text(self) -> str | None:
        """The time written at the top of the playback line; None without a line."""
        if self._position is None or self._duration is None:
            return None
        return format_time(self._position)

    def marker_handle_rect(self, index: int) -> QRectF:
        """The handle of the start (0) or end (1) marker."""
        x = self.x_at(self._end if index else self._start)
        return QRectF(
            x - theme.MARKER_HANDLE_WIDTH / 2,
            theme.MARKER_HANDLE_TOP,
            theme.MARKER_HANDLE_WIDTH,
            theme.MARKER_HANDLE_HEIGHT,
        )

    def position_label_rect(self) -> QRectF | None:
        """Where that time stands: centred on the line if it can be, always inside the
        box and always clear of the marker handles. Next to a handle it moves to one
        side of the line, whichever keeps it nearer."""
        text = self.position_text()
        if text is None or self._position is None:
            return None
        width = text_width(Text.TIME_ACTIVE, text) + 2 * _LABEL_PADDING
        line = self.x_at(self._position)
        nearest = theme.POSITION_LABEL_INSET
        furthest = self.width() - theme.POSITION_LABEL_INSET - width
        clearance = theme.POSITION_LABEL_CLEARANCE
        handles = [self.marker_handle_rect(index) for index in (0, 1)]

        def place(left: float) -> QRectF:
            left = min(max(left, nearest), furthest)
            return QRectF(left, theme.POSITION_LABEL_TOP, width, theme.POSITION_LABEL_HEIGHT)

        def clear(rect: QRectF) -> bool:
            return all(_distance(rect, handle) >= clearance for handle in handles)

        # Centred, then beside the line, then beyond a handle that is in the way.
        lefts = [line - width / 2, line + _LABEL_PADDING, line - _LABEL_PADDING - width]
        for handle in handles:
            lefts += [handle.right() + clearance, handle.left() - clearance - width]
        centred = place(lefts[0])
        if clear(centred):
            return centred
        candidates = [rect for rect in map(place, lefts[1:]) if clear(rect)]
        if not candidates:
            return centred  # cannot happen in a box wider than two times of day
        return min(candidates, key=lambda rect: abs(rect.center().x() - line))

    def marker_x(self, index: int) -> int:
        """Horizontal position of the start (0) or end (1) marker."""
        return round(self.x_at(self._end if index else self._start))

    def bar_count(self) -> int:
        track = self.width() - 2 * theme.WAVEFORM_INSET
        return max(1, int((track + theme.BAR_GAP) // (theme.BAR_WIDTH + theme.BAR_GAP)))

    def _min_selection(self) -> float:
        duration = self._duration or 0.0
        return min(duration, max(_MIN_SELECTION_SECONDS, duration * _MIN_SELECTION_SHARE))

    def _marker_at(self, x: float) -> int | None:
        if self._duration is None:
            return None
        distances = [abs(x - self.x_at(self._start)), abs(x - self.x_at(self._end))]
        nearest = 0 if distances[0] <= distances[1] else 1
        if distances[0] == distances[1] and x > self.x_at(self._end):
            nearest = 1
        return nearest if distances[nearest] <= self.HIT_DISTANCE else None

    # --- Input --------------------------------------------------------------

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() is not Qt.MouseButton.LeftButton or self._duration is None:
            return
        x = event.position().x()
        self._dragged = self._marker_at(x)
        if self._dragged is None:
            self.seekRequested.emit(min(max(self.time_at(x), self._start), self._end))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        x = event.position().x()
        if self._dragged is None:
            over_marker = self._marker_at(x) is not None
            self.setCursor(
                Qt.CursorShape.SizeHorCursor if over_marker else Qt.CursorShape.PointingHandCursor
            )
            return
        seconds = self.time_at(x)
        start, end = self._start, self._end
        if self._dragged == 0:
            start = max(min(seconds, end - self._min_selection()), 0.0)
        else:
            end = min(max(seconds, start + self._min_selection()), self._duration or 0.0)
        if (start, end) != (self._start, self._end):
            self._start, self._end = start, end
            self.update()
            self.trimChanged.emit(start, end)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._dragged = None

    # --- Painting -----------------------------------------------------------

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(400, theme.WAVEFORM_HEIGHT)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(200, theme.WAVEFORM_HEIGHT)

    def _levels(self) -> list[float]:
        """Bar heights in 0..1, the loudest bar of the file being 1."""
        assert self._waveform is not None
        count = self.bar_count()
        if self._bars is None or self._bars[0] != count:
            bars = self._waveform.bars(count)
            loudest = max(bars, default=0.0)
            self._bars = (count, [bar / loudest if loudest > 0 else 0.0 for bar in bars])
        return self._bars[1]

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        shape = QPainterPath()
        shape.addRoundedRect(box, theme.RADIUS_BOX, theme.RADIUS_BOX)
        painter.fillPath(shape, QColor(theme.RECESS))

        if self._waveform is not None:
            self._paint_bars(painter)
        elif self._message:
            painter.setFont(theme.font(Text.HEADING))
            painter.setPen(QColor(theme.BAR_OFF))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._message)

        if self._duration is not None:
            painter.save()
            painter.setClipPath(shape)
            if self._position is not None:
                x = self.x_at(self._position)
                painter.setPen(QPen(QColor(theme.ACCENT), 2))
                painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))
            for seconds in (self._start, self._end):
                self._paint_marker(painter, self.x_at(seconds))
            self._paint_position_label(painter)
            painter.restore()

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(theme.LINE), 1))
        painter.drawPath(shape)

    def _paint_bars(self, painter: QPainter) -> None:
        levels = self._levels()
        track = self.width() - 2 * theme.WAVEFORM_INSET
        pitch = track / len(levels)
        width = max(pitch - theme.BAR_GAP, 1.0)
        bottom = self.height() - theme.BAR_BOTTOM
        room = bottom - theme.BAR_TOP
        duration = self._duration or 0.0
        painter.setPen(Qt.PenStyle.NoPen)
        for index, level in enumerate(levels):
            left = theme.WAVEFORM_INSET + index * pitch + theme.BAR_GAP / 2
            middle = (index + 0.5) / len(levels) * duration
            inside = self._start <= middle <= self._end
            painter.setBrush(QColor(theme.BAR_ON if inside else theme.BAR_OFF))
            height = max(level * room, theme.BAR_MIN_HEIGHT)
            painter.drawRoundedRect(QRectF(left, bottom - height, width, height), 1.5, 1.5)

    def _paint_position_label(self, painter: QPainter) -> None:
        rect = self.position_label_rect()
        text = self.position_text()
        if rect is None or text is None:
            return
        # On a patch of the box colour from the upper edge down, so no line runs
        # through the digits or pokes out above them.
        patch = QRectF(rect.left(), 0, rect.width(), rect.bottom())
        painter.fillRect(patch, QColor(theme.RECESS))
        painter.setFont(theme.font(Text.TIME_ACTIVE))
        painter.setPen(QColor(theme.ACCENT))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def _paint_marker(self, painter: QPainter, x: float) -> None:
        painter.setPen(QPen(QColor(theme.INK), 2))
        painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))
        handle = QRectF(
            x - theme.MARKER_HANDLE_WIDTH / 2,
            theme.MARKER_HANDLE_TOP,
            theme.MARKER_HANDLE_WIDTH,
            theme.MARKER_HANDLE_HEIGHT,
        )  # as marker_handle_rect, for the x that is being painted
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.INK))
        radius = theme.MARKER_HANDLE_WIDTH / 2
        painter.drawRoundedRect(handle, radius, radius)


@dataclass(frozen=True)
class TimelineText:
    """One text of the timeline as it is drawn."""

    time: str
    label: str
    """"Anfang" or "Ende" behind the time of a trim point; empty if left out."""
    rect: QRectF

    @property
    def text(self) -> str:
        return f"{self.time} — {self.label}" if self.label else self.time


START, END, CUT_START, CUT_END, POSITION = "start", "end", "cut_start", "cut_end", "position"

_Span = tuple[float, float]
Placed = dict[str, TimelineText]


def _place_one(segments: list[_Span], wanted: float, width: float) -> float | None:
    """Left edge for a text of ``width`` as near to ``wanted`` as the free segments allow."""
    best: float | None = None
    for left, right in segments:
        if right - left >= width:
            place = min(max(wanted, left), right - width)
            if best is None or abs(place - wanted) < abs(best - wanted):
                best = place
    return best


def _place_pair(
    segments: list[_Span], wanted: tuple[float, float], widths: tuple[float, float], gap: float
) -> tuple[float, float] | None:
    """Left edges for two texts, the first left of the second, moved as little as
    possible from where they are wanted."""
    best: tuple[float, float] | None = None

    def offer(first: float, second: float) -> None:
        nonlocal best
        cost = abs(first - wanted[0]) + abs(second - wanted[1])
        if best is None or cost < abs(best[0] - wanted[0]) + abs(best[1] - wanted[1]):
            best = (first, second)

    for index, (left, right) in enumerate(segments):
        # Both in this segment.
        if right - left >= widths[0] + gap + widths[1]:
            last = right - widths[1]
            first = min(max(wanted[0], left), last - gap - widths[0])
            second = min(max(wanted[1], left + widths[0] + gap), last)
            overlap = first + widths[0] + gap - second
            if overlap > 0:
                # Too close: both give way, the first one more if the second cannot.
                move = min(overlap / 2, last - second)
                second += move
                first -= overlap - move
                if first < left:
                    second += left - first
                    first = left
            offer(first, second)
        # The first here, the second in a segment further right.
        if right - left >= widths[0]:
            first = min(max(wanted[0], left), right - widths[0])
            second_place = _place_one(segments[index + 1 :], wanted[1], widths[1])
            if second_place is not None:
                offer(first, second_place)
    return best


class Timeline(QWidget):
    """Times below the waveform: start and end of the file at the edges, the trim
    points in the accent colour below their markers and, while there is a playback
    line, its position.

    Nothing ever overlaps. The position comes first: whatever it would run into gives
    way. Trim points move aside, lose their "— Anfang"/"— Ende" if room is short and
    disappear only if there is no place at all; the times at the edges cannot move
    and disappear while the position stands on them.
    """

    _EDGE = 2
    _GAP = 14  # least distance between two texts

    def __init__(self) -> None:
        super().__init__()
        self._duration: float | None = None
        self._start: float | None = None
        self._end: float | None = None
        self._position: float | None = None
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_duration(self, duration: float | None) -> None:
        self._duration = duration if duration is not None and duration > 0 else None
        self._start = self._end = self._position = None
        self.update()

    def set_trim(self, start: float | None, end: float | None) -> None:
        """Trim points in seconds; None where the file is not trimmed."""
        duration = self._duration
        self._start = start if start and duration is not None else None
        self._end = end if end is not None and duration is not None and end < duration else None
        self.update()

    def set_position(self, seconds: float | None) -> None:
        """Playback position in seconds of the source; None while there is no line."""
        if seconds != self._position:
            self._position = seconds
            self.update()

    def start_text(self) -> str:
        return format_time(0)

    def end_text(self) -> str:
        return format_time(self._duration) if self._duration is not None else UNKNOWN_DURATION

    def cut_texts(self) -> list[str]:
        """The trim points as shown, e.g. "00:41 — Anfang"."""
        texts = self.texts()
        return [texts[kind].text for kind in (CUT_START, CUT_END) if kind in texts]

    def position_text(self) -> str | None:
        shown = self.texts().get(POSITION)
        return shown.time if shown is not None else None

    def texts(self) -> dict[str, TimelineText]:
        """Everything that is drawn, by kind (START, END, CUT_START, CUT_END, POSITION),
        each with its place."""
        height = float(self.height())
        furthest = self.width() - self._EDGE
        shown: dict[str, TimelineText] = {}
        taken: list[_Span] = []

        position: _Span | None = None
        if self._position is not None and self._duration is not None:
            time = format_time(self._position)
            width = float(text_width(Text.TIME_ACTIVE, time))
            marker = track_x(self.width(), self._duration, self._position)
            left = min(max(marker - width / 2, self._EDGE), furthest - width)
            position = (left, left + width)
            shown[POSITION] = TimelineText(time, "", QRectF(left, 0, width, height))
            taken.append(position)

        start_width = float(text_width(Text.TIME, self.start_text()))
        end_width = float(text_width(Text.TIME, self.end_text()))
        edges = (
            (START, self.start_text(), (float(self._EDGE), self._EDGE + start_width)),
            (END, self.end_text(), (furthest - end_width, float(furthest))),
        )
        kept: dict[str, TimelineText] = {}
        for kind, time, (left, right) in edges:
            near = position is not None and (
                left - self._GAP < position[1] and position[0] < right + self._GAP
            )
            if not near:
                kept[kind] = TimelineText(time, "", QRectF(left, 0, right - left, height))

        # A trim point that finds no room on its side of the position takes the place
        # of the time at that edge.
        wanted = (self._start is not None) + (self._end is not None)
        choices: list[tuple[str, ...]] = [(START, END)]
        if position is not None:
            choices += [(START,), (END,), ()]
        best: tuple[dict[str, TimelineText], Placed] | None = None
        for choice in choices:
            edge_texts = {kind: text for kind, text in kept.items() if kind in choice}
            spans = taken + [(text.rect.left(), text.rect.right()) for text in edge_texts.values()]
            cuts = self._place_cuts(self._free_segments(spans), position)
            if best is None or len(cuts) > len(best[1]):
                best = (edge_texts, cuts)
            if len(cuts) == wanted:
                break
        assert best is not None
        shown.update(best[0])
        shown.update(best[1])
        return shown

    def _free_segments(self, taken: list[_Span]) -> list[_Span]:
        """The stretches between the texts that are settled, a gap away from them."""
        segments: list[_Span] = []
        left = float(self._EDGE)
        for taken_left, taken_right in sorted(taken):
            if taken_left - self._GAP > left:
                segments.append((left, taken_left - self._GAP))
            left = max(left, taken_right + self._GAP)
        if self.width() - self._EDGE > left:
            segments.append((left, float(self.width() - self._EDGE)))
        return segments

    def _place_cuts(self, segments: list[_Span], position: _Span | None) -> dict[str, TimelineText]:
        """Places for the trim points in the free ``segments``. The texts always stand
        in the order of their times: a trim point before the playback position only
        left of it, one after it only right of it."""
        if self._duration is None:
            return {}

        def side(seconds: float, kind: str) -> list[_Span]:
            if position is None or self._position is None:
                return segments
            # On the line itself the start marker counts as before, the end as after.
            before = seconds < self._position or (seconds == self._position and kind == CUT_START)
            if before:
                return [span for span in segments if span[1] <= position[0]]
            return [span for span in segments if span[0] >= position[1]]

        cuts = []
        if self._start is not None:
            cuts.append((CUT_START, self._start, _(CUT_START_LABEL)))
        if self._end is not None:
            cuts.append((CUT_END, self._end, _(CUT_END_LABEL)))
        if not cuts:
            return {}
        height = float(self.height())

        def attempt(labelled: tuple[str, ...], kinds: tuple[str, ...]) -> Placed | None:
            chosen = [cut for cut in cuts if cut[0] in kinds]
            times = [format_time(seconds) for _, seconds, _ in chosen]
            labels = [label if kind in labelled else "" for kind, _, label in chosen]
            time_widths = [float(text_width(Text.TIME_ACTIVE, time)) for time in times]
            widths = [
                time_width + (text_width(Text.TIME, f" — {label}") if label else 0)
                for time_width, label in zip(time_widths, labels, strict=True)
            ]
            # The time, not the whole text, is centred below its marker.
            wanted = [
                track_x(self.width(), self._duration or 0.0, seconds) - time_width / 2
                for (_, seconds, _), time_width in zip(chosen, time_widths, strict=True)
            ]
            room = [side(seconds, kind) for kind, seconds, _ in chosen]
            lefts: tuple[float, ...] | None
            if len(chosen) == 2 and room[0] == room[1]:
                lefts = _place_pair(
                    room[0], (wanted[0], wanted[1]), (widths[0], widths[1]), self._GAP
                )
            elif len(chosen) == 2:
                # One on each side of the position: they cannot meet.
                both = [
                    _place_one(spans, left, width)
                    for spans, left, width in zip(room, wanted, widths, strict=True)
                ]
                lefts = None if None in both else tuple(left for left in both if left is not None)
            else:
                single = _place_one(room[0], wanted[0], widths[0])
                lefts = None if single is None else (single,)
            if lefts is None:
                return None
            return {
                kind: TimelineText(time, label, QRectF(left, 0, width, height))
                for (kind, _, _), time, label, left, width in zip(
                    chosen, times, labels, lefts, widths, strict=True
                )
            }

        everything = tuple(kind for kind, _, _ in cuts)
        # First without "— Anfang"/"— Ende" where room is short, only then without a
        # trim point.
        attempts: list[tuple[tuple[str, ...], tuple[str, ...]]] = [(everything, everything)]
        if len(everything) > 1 and position is not None:
            # Next to the position only the trim point that is short of room loses it.
            attempts += [((kind,), everything) for kind in reversed(everything)]
        attempts.append(((), everything))
        attempts += [((), (kind,)) for kind in everything if len(everything) > 1]
        for labelled, kinds in attempts:
            placed = attempt(labelled, kinds)
            if placed is not None:
                return placed
        return {}

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(200, QFontMetrics(theme.font(Text.TIME)).height() + 2)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        middle = Qt.AlignmentFlag.AlignVCenter
        for kind, shown in self.texts().items():
            accent = kind not in (START, END)
            painter.setFont(theme.font(Text.TIME_ACTIVE if accent else Text.TIME))
            painter.setPen(QColor(theme.ACCENT if accent else theme.MUTED))
            painter.drawText(shown.rect, middle | Qt.AlignmentFlag.AlignLeft, shown.time)
            if shown.label:
                painter.setFont(theme.font(Text.TIME))
                painter.setPen(QColor(theme.MUTED))
                painter.drawText(
                    shown.rect, middle | Qt.AlignmentFlag.AlignRight, f" — {shown.label}"
                )
