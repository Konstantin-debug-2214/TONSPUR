"""Left column: heading with file count and status pill, the list of files and the
button to add more (docs/design.md, "Aufbau")."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QContextMenuEvent,
    QHelpEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QMenu,
    QScrollArea,
    QSizePolicy,
    QToolTip,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from tonspur.core.formats import FORMATS, AudioFormat
from tonspur.core.i18n import N_, _
from tonspur.core.jobs import JobSnapshot, JobState, QueuePhase, QueueStatus
from tonspur.core.timecode import format_time
from tonspur.gui import theme
from tonspur.gui.theme import Text
from tonspur.gui.widgets import (
    BOUNCE_INTERVAL_MS,
    BOUNCE_STEPS,
    Badge,
    DashedButton,
    Icon,
    Label,
    StatusPill,
    draw_dots,
    draw_icon,
    text_width,
    translated,
)

_STATUS_COLORS = {
    QueuePhase.READY: theme.OK,
    QueuePhase.ANALYZING: theme.ACCENT,
    QueuePhase.CONVERTING: theme.ACCENT,
    QueuePhase.DONE: theme.OK,
    QueuePhase.ERROR: theme.ERROR,
}
_PULSING = (QueuePhase.ANALYZING, QueuePhase.CONVERTING)

# Only marked; translated where they are shown (tonspur.core.i18n).
REVEAL_ACTION = N_("Im Ordner zeigen")
DELETE_FILE_ACTION = N_("Datei löschen")
REMOVE_ACTION = N_("Aus Warteschlange entfernen")
REMOVE_DONE_ACTION = N_("Fertige entfernen")
CLEAR_ACTION = N_("Warteschlange leeren")
CLIP_BUTTON = N_("Ausschnitt")
CLIP_TOOLTIP = N_("Legt aus den Schnittmarken einen Ausschnitt als eigene Zeile an")

Trim = tuple[float | None, float | None]


def percent(fraction: float) -> str:
    """Progress as shown in a row: "42 %" (in English "42%")."""
    return _("{percent} %").format(percent=f"{fraction * 100:.0f}")


def clip_label(trim: Trim, duration: float | None) -> str:
    """Name of a clip: "Ausschnitt 00:10–00:31". Its row shows scissors and the times."""
    return _("Ausschnitt {times}").format(times=clip_times(trim, duration))


def clip_times(trim: Trim, duration: float | None) -> str:
    """The times of a clip: "00:10–00:31", or only the start if its end is unknown."""
    start, end = trim
    end = end if end is not None else duration
    times = format_time(start or 0.0)
    if end is not None:
        times += "–" + format_time(end)
    return times


class QueueHeading(QWidget):
    """ "WARTESCHLANGE", the number of files and, on the right, the status pill.

    The longer status texts do not fit next to the heading in this narrow column;
    then the word gives way, the count and the status stay.
    """

    _SPACING = 10

    def __init__(self) -> None:
        super().__init__()
        self.title = translated(Label("", Text.HEADING, "muted"), N_("WARTESCHLANGE"))
        self.count = Badge("0", Badge.Kind.COUNT)
        self.status = StatusPill()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(self._SPACING)
        layout.addWidget(self.title)
        layout.addWidget(self.count)
        layout.addStretch(1)
        layout.addWidget(self.status)
        self.setFixedHeight(theme.SECTION_HEAD_HEIGHT)
        self.setFixedWidth(theme.QUEUE_WIDTH)

    def set_count(self, count: int) -> None:
        self.count.setText(str(count))
        self._fit()

    def set_status(self, status: QueueStatus) -> None:
        self.status.setStatus(
            status.label, _STATUS_COLORS[status.phase], pulsing=status.phase in _PULSING
        )
        self._fit()

    def _fit(self) -> None:
        needed = (
            self.title.sizeHint().width()
            + self.count.sizeHint().width()
            + self.status.sizeHint().width()
            + 2 * self._SPACING
        )
        self.title.setVisible(needed <= theme.QUEUE_WIDTH)


@dataclass(frozen=True)
class _Row:
    job_id: int
    name: str
    state: JobState
    progress: float
    error: str | None
    notices: tuple[str, ...]
    number: int | None = None
    """Running number of an original; a clip has none."""
    source: str | None = None
    """For a clip: the name of the file it is cut from."""
    times: str = ""
    """For a clip: its times, shown behind the scissors instead of its name."""
    format: str = ""
    """Target format as shown small in the row, e.g. "MP3"."""

    @property
    def clip(self) -> bool:
        return self.number is None

    @property
    def hint(self) -> bool:
        """Done, but with something the user should know about."""
        return self.state is JobState.DONE and bool(self.notices)


class _QueueRows(QWidget):
    """The rows themselves, drawn in one widget that the list scrolls."""

    selected = Signal(int)
    contextRequested = Signal(int, QPoint)  # noqa: N815 (job id, global position)

    _NUMBER_X = 14
    _NAME_X = 46
    _CLIP_INDENT = 12
    _CLIP_ICON = 19  # scissors in front of the times of a clip
    _FORMAT_GAP = 8  # between the name and the target format
    _STATUS_WIDTH = 46

    def __init__(self) -> None:
        super().__init__()
        self._rows: list[_Row] = []
        self._selected: int | None = None
        self._phase = 0  # of the hopping dots of rows that are being analysed
        self._timer = QTimer(self)
        self._timer.setInterval(BOUNCE_INTERVAL_MS)
        self._timer.timeout.connect(self._advance)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_rows(self, rows: list[_Row], selected: int | None) -> None:
        if len(rows) != len(self._rows):
            self.updateGeometry()
        self._rows, self._selected = rows, selected
        working = any(row.state is JobState.ANALYZING for row in rows)
        if working != self._timer.isActive():
            self._phase = 0
            if working:
                self._timer.start()
            else:
                self._timer.stop()
        self.update()

    def is_animating(self) -> bool:
        """True while the dots of at least one row hop."""
        return self._timer.isActive()

    def phase(self) -> int:
        return self._phase

    def _advance(self) -> None:
        self._phase = (self._phase + 1) % BOUNCE_STEPS
        self.update()

    def row_count(self) -> int:
        return len(self._rows)

    def row_rect(self, index: int) -> QRect:
        return QRect(0, index * theme.QUEUE_ROW_HEIGHT, self.width(), theme.QUEUE_ROW_HEIGHT)

    def row_name(self, index: int) -> str:
        return self._rows[index].name

    def format_text(self, index: int) -> str:
        """The target format the row shows, e.g. "MP3"."""
        return self._rows[index].format

    def is_clip_row(self, index: int) -> bool:
        return self._rows[index].clip

    def name_x(self, index: int) -> int:
        """Where the name of a row begins; a clip is indented."""
        return self._NAME_X + (self._CLIP_INDENT if self._rows[index].clip else 0)

    def status_text(self, index: int) -> str:
        """What the row shows on the right, as a word (for tests and tooltips)."""
        row = self._rows[index]
        if row.state is JobState.FAILED:
            return _("Fehler")
        if row.state is JobState.RUNNING:
            return percent(row.progress)
        if row.state is JobState.ANALYZING:
            return _("Analyse")
        if row.hint:
            return _("Hinweis")
        if row.job_id == self._selected:
            return _("gewählt")
        if row.state is JobState.DONE:
            return _("fertig")
        return _("wartet")

    def tooltip_text(self, index: int) -> str:
        """The full name of the row, also when it is shortened, and below it what
        went wrong or the notices of the conversion, word for word."""
        row = self._rows[index]
        name = f"{row.source} · {row.name}" if row.source else row.name
        return "\n".join([name, *([row.error] if row.error else []), *row.notices])

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(theme.QUEUE_WIDTH - 2, max(len(self._rows), 1) * theme.QUEUE_ROW_HEIGHT)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        index = int(event.position().y()) // theme.QUEUE_ROW_HEIGHT
        if event.button() is Qt.MouseButton.LeftButton and 0 <= index < len(self._rows):
            self.selected.emit(self._rows[index].job_id)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:  # noqa: N802
        index = event.pos().y() // theme.QUEUE_ROW_HEIGHT
        if 0 <= index < len(self._rows):
            self.contextRequested.emit(self._rows[index].job_id, event.globalPos())

    def event(self, event: QEvent) -> bool:
        if isinstance(event, QHelpEvent) and event.type() is QEvent.Type.ToolTip:
            index = event.pos().y() // theme.QUEUE_ROW_HEIGHT
            if 0 <= index < len(self._rows):
                QToolTip.showText(event.globalPos(), self.tooltip_text(index), self)
            return True
        return super().event(event)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor(theme.RECESS))
        if not self._rows:
            painter.setFont(theme.font(Text.ROW))
            painter.setPen(QColor(theme.MUTED))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, _("Noch keine Dateien"))
            return
        for index, row in enumerate(self._rows):
            rect = self.row_rect(index)
            if row.job_id == self._selected:
                painter.fillRect(rect, QColor(theme.ACCENT_SOFT))
            if index:
                painter.setPen(QPen(QColor(theme.LINE), 1))
                painter.drawLine(rect.topLeft(), rect.topRight())
            self._paint_row(painter, index, row, rect)

    def _paint_row(self, painter: QPainter, index: int, row: _Row, rect: QRect) -> None:
        failed = row.state is JobState.FAILED
        align = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        if row.number is not None:
            painter.setFont(theme.font(Text.ROW_NUMBER))
            painter.setPen(QColor(theme.MUTED))
            painter.drawText(rect.adjusted(self._NUMBER_X, 0, 0, 0), align, f"{row.number:02d}")
        name_font = theme.font(Text.ROW)
        painter.setFont(name_font)
        painter.setPen(QColor(theme.ERROR if failed else theme.INK))
        name_rect = rect.adjusted(self.name_x(index), 0, -self._STATUS_WIDTH, 0)
        if row.format:
            # The target format stands small in front of the status.
            painter.setFont(theme.font(Text.ROW_NUMBER))
            painter.setPen(QColor(theme.MUTED))
            painter.drawText(
                name_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, row.format
            )
            width = text_width(Text.ROW_NUMBER, row.format) + self._FORMAT_GAP
            name_rect.setRight(name_rect.right() - width)
            painter.setFont(name_font)
            painter.setPen(QColor(theme.ERROR if failed else theme.INK))
        shown = row.name
        if row.clip:
            # Scissors stand for the word, which the narrow column has no room for.
            centre = QPointF(name_rect.left() + 6, rect.center().y() + 1)
            draw_icon(painter, Icon.SCISSORS, centre, theme.MUTED, 12)
            painter.setFont(name_font)
            painter.setPen(QColor(theme.ERROR if failed else theme.INK))
            name_rect.setLeft(name_rect.left() + self._CLIP_ICON)
            shown = row.times
        name = painter.fontMetrics().elidedText(
            shown, Qt.TextElideMode.ElideMiddle, name_rect.width()
        )
        painter.drawText(name_rect, align, name)

        status_rect = rect.adjusted(rect.width() - self._STATUS_WIDTH, 0, 0, 0)
        center = QPointF(status_rect.center().x() + 2, status_rect.center().y() + 1)
        if failed:
            draw_icon(painter, Icon.ALERT, center, theme.ERROR)
        elif row.state is JobState.RUNNING:
            painter.setFont(theme.font(Text.ROW_NUMBER))
            painter.setPen(QColor(theme.ACCENT))
            painter.drawText(
                status_rect.adjusted(0, 0, -10, 0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                percent(row.progress),
            )
        elif row.state is JobState.ANALYZING:
            draw_dots(painter, center, theme.MUTED, 14, self._phase)
        elif row.hint:
            draw_icon(painter, Icon.ALERT, center, theme.ACCENT)
        elif row.job_id == self._selected:
            draw_icon(painter, Icon.PLAY, center, theme.INK, 11)
        elif row.state is JobState.DONE:
            draw_icon(painter, Icon.CHECK, center, theme.INK)
        else:
            draw_icon(painter, Icon.DOTS, center, theme.MUTED, 14)


class _BoxFrame(QWidget):
    """Lies on top of the list: rounds its corners and draws the border."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        shape = QPainterPath()
        shape.addRoundedRect(box, theme.RADIUS_BOX, theme.RADIUS_BOX)
        outside = QPainterPath()
        outside.addRect(QRectF(self.rect()))
        painter.fillPath(outside.subtracted(shape), QColor(theme.SURFACE))
        painter.setPen(QPen(QColor(theme.LINE), 1))
        painter.drawPath(shape)


class QueueList(QWidget):
    """The box with the files. It is as high as its rows and scrolls inside once
    the column offers less room than that."""

    selected = Signal(int)
    contextRequested = Signal(int, QPoint)  # noqa: N815

    def __init__(self) -> None:
        super().__init__()
        self.rows = _QueueRows()
        self.rows.selected.connect(self.selected)
        self.rows.contextRequested.connect(self.contextRequested)
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidget(self.rows)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.addWidget(self.scroll_area)
        self._frame = _BoxFrame(self)
        self.setFixedWidth(theme.QUEUE_WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Maximum)

    def set_jobs(
        self,
        jobs: list[JobSnapshot],
        selected: int | None,
        trims: Mapping[int, Trim] | None = None,
        formats: Mapping[int, AudioFormat] | None = None,
    ) -> None:
        rows: list[_Row] = []
        number = 0
        for job in jobs:
            # Error and notices in the language of the window at this moment.
            error = str(job.error) if job.error is not None else None
            common = (job.state, job.progress, error, tuple(map(str, job.notices)))
            target = FORMATS[(formats or {}).get(job.id, job.settings.format)].label
            if job.parent is None:
                number += 1
                rows.append(_Row(job.id, job.source.name, *common, number=number, format=target))
            else:
                trim = (trims or {}).get(job.id, (job.settings.start, job.settings.end))
                duration = job.info.duration if job.info is not None else None
                rows.append(
                    _Row(
                        job.id,
                        clip_label(trim, duration),
                        *common,
                        source=job.source.name,
                        format=target,
                        times=clip_times(trim, duration),
                    )
                )
        changed = len(rows) != self.rows.row_count()
        self.rows.set_rows(rows, selected)
        if changed:
            self.updateGeometry()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(theme.QUEUE_WIDTH, self.rows.sizeHint().height() + 2)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(theme.QUEUE_WIDTH, theme.QUEUE_ROW_HEIGHT + 2)

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._frame.setGeometry(self.rect())
        self._frame.raise_()


class QueuePanel(QWidget):
    """The whole left column."""

    selected = Signal(int)
    addRequested = Signal()  # noqa: N815
    clipRequested = Signal()  # noqa: N815
    revealRequested = Signal(object)  # noqa: N815 (Path of a converted file)
    deleteFileRequested = Signal(int)  # noqa: N815 (job id of a finished row)
    removeRequested = Signal(int)  # noqa: N815 (job id)
    removeDoneRequested = Signal()  # noqa: N815
    clearRequested = Signal()  # noqa: N815

    def __init__(self) -> None:
        super().__init__()
        self._jobs: dict[int, JobSnapshot] = {}
        self._outputs: Mapping[int, Sequence[Path]] = {}
        self.menu: QMenu | None = None
        self.heading = QueueHeading()
        self.list = QueueList()
        self.list.selected.connect(self.selected)
        self.list.contextRequested.connect(self.show_context_menu)
        self.add_button = translated(DashedButton(""), N_("+ Dateien hinzufügen"))
        self.add_button.clicked.connect(self.addRequested)
        # Cuts the part between the markers of the selected file into a row of its own.
        self.clip_button = translated(
            DashedButton("", Icon.SCISSORS), CLIP_BUTTON, tip=CLIP_TOOLTIP
        )
        self.clip_button.setEnabled(False)
        self.clip_button.clicked.connect(self.clipRequested)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.heading)
        layout.addSpacing(theme.SECTION_HEAD_GAP)
        layout.addWidget(self.list)
        layout.addSpacing(12)
        layout.addWidget(self.add_button)
        layout.addSpacing(8)
        layout.addWidget(self.clip_button)
        layout.addStretch(1)
        self.setFixedWidth(theme.QUEUE_WIDTH)

    def set_jobs(
        self,
        jobs: list[JobSnapshot],
        selected: int | None,
        trims: Mapping[int, Trim] | None = None,
        formats: Mapping[int, AudioFormat] | None = None,
        outputs: Mapping[int, Sequence[Path]] | None = None,
    ) -> None:
        """``trims`` holds the current markers of the clips, for their names, and
        ``formats`` the target format of every row; without them the rows show what
        the jobs were last converted with. ``outputs`` lists the files every row has
        written so far, oldest first; without it only that of a finished row counts."""
        self._jobs = {job.id: job for job in jobs}
        self._outputs = outputs if outputs is not None else {}
        self.heading.set_count(len(jobs))
        self.list.set_jobs(jobs, selected, trims, formats)

    def last_output(self, job_id: int) -> Path | None:
        """The file this row has written last and that still exists."""
        job = self._jobs.get(job_id)
        files = list(self._outputs.get(job_id, ()))
        if job is not None and job.output is not None and job.output not in files:
            files.append(job.output)
        return next((path for path in reversed(files) if path.exists()), None)

    def context_menu(self, job_id: int) -> QMenu | None:
        """The menu of a row. The file it has written last can be shown in its folder
        or deleted, also when the row waits to be converted again. A failed row tells
        what went wrong, a finished one its notices; every row can be removed from the
        queue, and so can all finished ones or all rows at once."""
        job = self._jobs.get(job_id)
        if job is None:
            return None
        menu = QMenu(self)

        def add(text: str, signal: Callable[[], object], enabled: bool = True) -> None:
            action = QAction(text, menu)
            action.setEnabled(enabled)
            action.triggered.connect(lambda: signal())
            menu.addAction(action)

        def tell(text: str, tone: str) -> None:
            message = Label(text, Text.SMALL, tone)
            message.setWordWrap(True)
            message.setFixedWidth(theme.MENU_TEXT_WIDTH)
            message.setContentsMargins(10, 6, 10, 6)
            holder = QWidgetAction(menu)
            holder.setDefaultWidget(message)
            menu.addAction(holder)

        if job.state is JobState.FAILED and job.error:
            tell(str(job.error), "error")
            menu.addSeparator()
        elif job.state is JobState.DONE and job.notices:
            for notice in job.notices:
                tell(str(notice), "accent")
            menu.addSeparator()
        output = self.last_output(job_id)
        if output is not None:
            add(_(REVEAL_ACTION), lambda: self.revealRequested.emit(output))
            add(_(DELETE_FILE_ACTION), lambda: self.deleteFileRequested.emit(job_id))
            menu.addSeparator()
        add(_(REMOVE_ACTION), lambda: self.removeRequested.emit(job_id))
        done = any(other.state is JobState.DONE for other in self._jobs.values())
        add(_(REMOVE_DONE_ACTION), self.removeDoneRequested.emit, enabled=done)
        add(_(CLEAR_ACTION), self.clearRequested.emit)
        return menu

    def show_context_menu(self, job_id: int, position: QPoint) -> None:
        if self.menu is not None:
            self.menu.close()
            self.menu.deleteLater()
        self.menu = self.context_menu(job_id)
        if self.menu is not None:
            self.menu.popup(position)

    def set_status(self, status: QueueStatus) -> None:
        self.heading.set_status(status)
