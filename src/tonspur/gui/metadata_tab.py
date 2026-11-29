"""Tab "Metadaten & Cover": cover, the four tag fields and the state of the online
search (docs/design.md, "Reiter „Metadaten & Cover“")."""

from PySide6.QtCore import QPointF, QRectF, QRegularExpression, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QImage,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QRegularExpressionValidator,
)
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from tonspur.core.cover import Cover
from tonspur.core.lookup import UNAVAILABLE_NOTICE
from tonspur.core.metadata import Tags
from tonspur.gui import theme
from tonspur.gui.session import FileMetadata, LookupState
from tonspur.gui.theme import Text
from tonspur.gui.widgets import (
    Badge,
    ElidedLabel,
    Icon,
    Label,
    PillButton,
    Switch,
    draw_icon,
    set_tone,
)

WAV_HINT = "WAV: Cover wird nicht gespeichert"
NO_COVER = "Kein Cover"

STATUS_TEXTS = {
    LookupState.WAITING: "",
    LookupState.SEARCHING: "Suche bei MusicBrainz …",
    LookupState.FOUND: "automatisch gefunden über MusicBrainz",
    LookupState.NOT_FOUND: "Kein sicherer Treffer bei MusicBrainz, Metadaten aus der Quelldatei",
    LookupState.UNAVAILABLE: UNAVAILABLE_NOTICE.rstrip("."),
    LookupState.OFF: "Online-Suche ausgeschaltet",
}
ONLINE_SEARCH = "Online-Suche"
ONLINE_TIP = (
    "Sucht Tags und Cover bei MusicBrainz, AcoustID und im Cover Art Archive.\n"
    "Aus: Tonspur verbindet sich nicht mit dem Internet."
)
_STATUS_TONES = {LookupState.FOUND: "ok", LookupState.UNAVAILABLE: "accent"}

_LEFT_WIDTH = 294  # cover, its texts and the WAV hint
_COVER_GAP = 16
_CHECK_WIDTH = 18  # room for the check mark in front of the status text

_FIELDS = (("artist", "INTERPRET"), ("title", "TITEL"), ("album", "ALBUM"), ("year", "JAHR"))


class CoverView(QWidget):
    """The cover as a rounded square; an empty box says so if there is none."""

    def __init__(self) -> None:
        super().__init__()
        self._pixmap: QPixmap | None = None
        self.setFixedSize(theme.COVER_SIZE, theme.COVER_SIZE)

    def set_cover(self, cover: Cover | None) -> QSize | None:
        """Show ``cover``; returns its size in pixels, None if it cannot be shown."""
        image = QImage.fromData(cover.data) if cover is not None else QImage()
        self._pixmap = None if image.isNull() else QPixmap.fromImage(image)
        self.update()
        return None if image.isNull() else image.size()

    def has_cover(self) -> bool:
        return self._pixmap is not None

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        shape = QPainterPath()
        shape.addRoundedRect(box, theme.RADIUS_COVER, theme.RADIUS_COVER)
        painter.fillPath(shape, QColor(theme.RECESS))
        if self._pixmap is not None:
            painter.save()
            painter.setClipPath(shape)
            # Fill the square; whatever does not fit is cropped evenly.
            side = min(self._pixmap.width(), self._pixmap.height())
            source = QRectF(
                (self._pixmap.width() - side) / 2, (self._pixmap.height() - side) / 2, side, side
            )
            painter.drawPixmap(QRectF(self.rect()), self._pixmap, source)
            painter.restore()
        else:
            painter.setFont(theme.font(Text.HEADING))
            painter.setPen(QColor(theme.BAR_OFF))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "KEIN COVER")
        painter.setPen(QPen(QColor(theme.LINE), 1))
        painter.drawPath(shape)


class _StatusLine(QWidget):
    """State of the online search, with a check mark when something was found."""

    def __init__(self) -> None:
        super().__init__()
        self._check = False
        # The longest text takes two lines next to the button; the height is fixed
        # for two, so nothing moves when the state changes.
        self.label = Label("", Text.STATUS, "muted")
        self.label.setWordWrap(True)
        self.setFixedHeight(2 * self.label.fontMetrics().lineSpacing() + 2)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.label)

    def set_state(self, state: LookupState) -> None:
        self._check = state is LookupState.FOUND
        # Without the check mark the text is flush left with the fields above.
        left = _CHECK_WIDTH if self._check else 0
        layout = self.layout()
        assert layout is not None
        layout.setContentsMargins(left, 0, 0, 0)
        self.label.setText(STATUS_TEXTS[state])
        set_tone(self.label, _STATUS_TONES.get(state, "muted"))
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        if self._check:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            draw_icon(painter, Icon.CHECK, QPointF(6, self.height() / 2 + 1), theme.OK, 11)


class MetadataTab(QWidget):
    """Shows the FileMetadata of the selected file and reports what the user changes."""

    tagsEdited = Signal(object)  # noqa: N815 (Tags)
    replaceCoverRequested = Signal()  # noqa: N815
    searchRequested = Signal()  # noqa: N815
    onlineSearchToggled = Signal(bool)  # noqa: N815

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("metadataTab")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)

        self.cover = CoverView()
        self.cover_title = ElidedLabel(NO_COVER, Text.BODY)
        self.cover_details = ElidedLabel("", Text.SMALL, "muted")
        self.replace_button = PillButton("Ersetzen", PillButton.Kind.ACTION)
        self.replace_button.clicked.connect(self.replaceCoverRequested)
        self.wav_hint = Badge(WAV_HINT)
        policy = self.wav_hint.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.wav_hint.setSizePolicy(policy)

        text_column = QWidget()
        text_column.setFixedWidth(_LEFT_WIDTH - theme.COVER_SIZE - _COVER_GAP)
        cover_texts = QVBoxLayout(text_column)
        cover_texts.setContentsMargins(0, 0, 0, 0)
        cover_texts.setSpacing(2)
        cover_texts.addSpacing(4)
        cover_texts.addWidget(self.cover_title)
        cover_texts.addWidget(self.cover_details)
        cover_texts.addSpacing(12)
        cover_texts.addWidget(self.replace_button)
        cover_texts.addStretch(1)
        cover_row = QHBoxLayout()
        cover_row.setSpacing(_COVER_GAP)
        cover_row.addWidget(self.cover, 0, Qt.AlignmentFlag.AlignTop)
        cover_row.addWidget(text_column)
        left = QWidget()
        left.setFixedWidth(_LEFT_WIDTH)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(0)
        left_layout.addLayout(cover_row)
        left_layout.addSpacing(12)
        left_layout.addWidget(self.wav_hint)
        left_layout.addStretch(1)

        self.fields: dict[str, QLineEdit] = {}
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(27)
        grid.setVerticalSpacing(14)
        for index, (name, heading) in enumerate(_FIELDS):
            edit = QLineEdit()
            edit.setFont(theme.font(Text.BODY))
            edit.textEdited.connect(self._on_edited)
            self.fields[name] = edit
            cell = QVBoxLayout()
            cell.setSpacing(1)
            cell.addWidget(Label(heading, Text.HEADING, "muted"))
            cell.addWidget(edit)
            grid.addLayout(cell, index // 2, index % 2)
        self.fields["year"].setValidator(
            QRegularExpressionValidator(QRegularExpression(r"\d{0,4}"), self)
        )
        self.fields["year"].setPlaceholderText("JJJJ")

        self.status = _StatusLine()
        self.search_button = PillButton("Erneut suchen", PillButton.Kind.ACTION, Icon.REFRESH)
        self.search_button.clicked.connect(self.searchRequested)

        # Applies to every file, so it stays usable while no file is selected.
        self._online = True
        self.online_switch = Switch()
        self.online_switch.setChecked(True)
        self.online_switch.toggled.connect(self._on_online_toggled)
        self.online_label = Label(ONLINE_SEARCH, Text.BODY)
        for widget in (self.online_switch, self.online_label):
            widget.setToolTip(ONLINE_TIP)
        online = QHBoxLayout()
        online.setSpacing(8)
        online.addWidget(self.online_switch, 0, Qt.AlignmentFlag.AlignVCenter)
        online.addWidget(self.online_label, 0, Qt.AlignmentFlag.AlignVCenter)

        status_row = QHBoxLayout()
        status_row.setSpacing(12)
        status_row.addWidget(self.status, 1)
        status_row.addLayout(online)
        status_row.addSpacing(4)
        status_row.addWidget(self.search_button, 0, Qt.AlignmentFlag.AlignVCenter)

        right = QVBoxLayout()
        right.setSpacing(0)
        right.addLayout(grid)
        right.addSpacing(16)
        right.addLayout(status_row)
        right.addStretch(1)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        layout.addWidget(left)
        layout.addLayout(right, 1)
        self.set_wav_target(False)
        self._entry: FileMetadata | None = None
        self.show_metadata(None)

    def set_online_search(self, on: bool) -> None:
        """Show the state of the online search without reporting it as a change."""
        self._online = on
        self.online_switch.blockSignals(True)
        self.online_switch.setChecked(on)
        self.online_switch.blockSignals(False)
        self.show_metadata(self._entry)

    def online_search(self) -> bool:
        return self._online

    def _on_online_toggled(self, on: bool) -> None:
        self._online = on
        self.show_metadata(self._entry)
        self.onlineSearchToggled.emit(on)

    def tags(self) -> Tags:
        return Tags(**{name: edit.text() for name, edit in self.fields.items()})

    def set_wav_target(self, wav: bool) -> None:
        self.wav_hint.setVisible(wav)

    def show_metadata(self, entry: FileMetadata | None) -> None:
        """Show the metadata of a file; None empties and locks the tab."""
        self._entry = entry
        loaded = entry is not None and entry.loaded
        for name, edit in self.fields.items():
            value = (getattr(entry.tags, name) or "") if entry is not None and loaded else ""
            # Leave the field alone while the user types in it.
            if edit.text() != value:
                edit.setText(value)
            edit.setEnabled(loaded)
        self.replace_button.setEnabled(loaded)
        self.search_button.setEnabled(
            self._online
            and loaded
            and entry is not None
            and entry.lookup is not LookupState.SEARCHING
        )
        if entry is None:
            self.status.set_state(LookupState.WAITING)
        elif not self._online and loaded:
            self.status.set_state(LookupState.OFF)  # also for what was found before
        else:
            self.status.set_state(entry.lookup)

        cover = entry.cover if entry is not None else None
        size = self.cover.set_cover(cover)
        if entry is None or size is None:
            self.cover_title.setFullText(NO_COVER)
            self.cover_details.setFullText("")
            return
        self.cover_title.setFullText(entry.tags.album or entry.tags.title or "Cover")
        origin = entry.cover_origin.value if entry.cover_origin is not None else ""
        self.cover_details.setFullText(f"{size.width()} × {size.height()} · {origin}")

    def _on_edited(self) -> None:
        self.tagsEdited.emit(self.tags())
