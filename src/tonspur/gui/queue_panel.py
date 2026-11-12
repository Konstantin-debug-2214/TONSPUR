"""Left column: heading with file count and status pill, the list of files and the
button to add more (docs/design.md, "Aufbau")."""

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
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
    QScrollArea,
    QSizePolicy,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from tonspur.core.jobs import JobSnapshot, JobState, QueuePhase, QueueStatus
from tonspur.gui import theme
from tonspur.gui.theme import Text
from tonspur.gui.widgets import Badge, DashedButton, Icon, Label, StatusPill, draw_icon

_STATUS_COLORS = {
    QueuePhase.READY: theme.OK,
    QueuePhase.ANALYZING: theme.ACCENT,
    QueuePhase.CONVERTING: theme.ACCENT,
    QueuePhase.DONE: theme.OK,
    QueuePhase.ERROR: theme.ERROR,
}
_PULSING = (QueuePhase.ANALYZING, QueuePhase.CONVERTING)


class QueueHeading(QWidget):
    """ "WARTESCHLANGE", the number of files and, on the right, the status pill.

    The longer status texts do not fit next to the heading in this narrow column;
    then the word gives way, the count and the status stay.
    """

    _SPACING = 10

    def __init__(self) -> None:
        super().__init__()
        self.title = Label("WARTESCHLANGE", Text.HEADING, "muted")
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


class _QueueRows(QWidget):
    """The rows themselves, drawn in one widget that the list scrolls."""

    selected = Signal(int)

    _NUMBER_X = 14
    _NAME_X = 46
    _STATUS_WIDTH = 46

    def __init__(self) -> None:
        super().__init__()
        self._rows: list[_Row] = []
        self._selected: int | None = None
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_rows(self, rows: list[_Row], selected: int | None) -> None:
        if len(rows) != len(self._rows):
            self.updateGeometry()
        self._rows, self._selected = rows, selected
        self.update()

    def row_count(self) -> int:
        return len(self._rows)

    def row_rect(self, index: int) -> QRect:
        return QRect(0, index * theme.QUEUE_ROW_HEIGHT, self.width(), theme.QUEUE_ROW_HEIGHT)

    def status_text(self, index: int) -> str:
        """What the row shows on the right, as a word (for tests and tooltips)."""
        row = self._rows[index]
        if row.state is JobState.FAILED:
            return "Fehler"
        if row.state is JobState.RUNNING:
            return f"{row.progress * 100:.0f} %"
        if row.job_id == self._selected:
            return "gewählt"
        if row.state is JobState.DONE:
            return "fertig"
        return "wartet"

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(theme.QUEUE_WIDTH - 2, max(len(self._rows), 1) * theme.QUEUE_ROW_HEIGHT)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        index = int(event.position().y()) // theme.QUEUE_ROW_HEIGHT
        if event.button() is Qt.MouseButton.LeftButton and 0 <= index < len(self._rows):
            self.selected.emit(self._rows[index].job_id)

    def event(self, event: QEvent) -> bool:
        if isinstance(event, QHelpEvent) and event.type() is QEvent.Type.ToolTip:
            index = event.pos().y() // theme.QUEUE_ROW_HEIGHT
            if 0 <= index < len(self._rows):
                row = self._rows[index]
                lines = [row.name, *([row.error] if row.error else []), *row.notices]
                QToolTip.showText(event.globalPos(), "\n".join(lines), self)
            return True
        return super().event(event)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor(theme.RECESS))
        if not self._rows:
            painter.setFont(theme.font(Text.ROW))
            painter.setPen(QColor(theme.MUTED))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Noch keine Dateien")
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
        painter.setFont(theme.font(Text.ROW_NUMBER))
        painter.setPen(QColor(theme.MUTED))
        painter.drawText(rect.adjusted(self._NUMBER_X, 0, 0, 0), align, f"{index + 1:02d}")

        name_font = theme.font(Text.ROW)
        painter.setFont(name_font)
        painter.setPen(QColor(theme.ERROR if failed else theme.INK))
        name_rect = rect.adjusted(self._NAME_X, 0, -self._STATUS_WIDTH, 0)
        name = painter.fontMetrics().elidedText(
            row.name, Qt.TextElideMode.ElideMiddle, name_rect.width()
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
                f"{row.progress * 100:.0f} %",
            )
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

    def __init__(self) -> None:
        super().__init__()
        self.rows = _QueueRows()
        self.rows.selected.connect(self.selected)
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

    def set_jobs(self, jobs: list[JobSnapshot], selected: int | None) -> None:
        rows = [
            _Row(job.id, job.source.name, job.state, job.progress, job.error, job.notices)
            for job in jobs
        ]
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

    def __init__(self) -> None:
        super().__init__()
        self.heading = QueueHeading()
        self.list = QueueList()
        self.list.selected.connect(self.selected)
        self.add_button = DashedButton("+ Dateien hinzufügen")
        self.add_button.clicked.connect(self.addRequested)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.heading)
        layout.addSpacing(theme.SECTION_HEAD_GAP)
        layout.addWidget(self.list)
        layout.addSpacing(12)
        layout.addWidget(self.add_button)
        layout.addStretch(1)
        self.setFixedWidth(theme.QUEUE_WIDTH)

    def set_jobs(self, jobs: list[JobSnapshot], selected: int | None) -> None:
        self.heading.set_count(len(jobs))
        self.list.set_jobs(jobs, selected)

    def set_status(self, status: QueueStatus) -> None:
        self.heading.set_status(status)
