"""The main window (docs/design.md): header, queue on the left, the selected file with
its tabs on the right, footer with the main button."""

import ctypes
import logging
import sys
from importlib.metadata import version
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPoint, QSettings, Qt
from PySide6.QtGui import (
    QCloseEvent,
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QGuiApplication,
    QMouseEvent,
    QResizeEvent,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from tonspur.core.errors import TonspurError
from tonspur.core.formats import INPUT_EXTENSIONS, AudioFormat
from tonspur.core.jobs import JobSnapshot, QueuePhase, QueueStatus
from tonspur.gui import theme
from tonspur.gui.export_tab import ExportTab
from tonspur.gui.file_panel import FileHeader, TabBar, Timeline, WaveformPlaceholder
from tonspur.gui.metadata_tab import MetadataTab
from tonspur.gui.queue_panel import QueuePanel
from tonspur.gui.session import ExportOptions, Session
from tonspur.gui.settings import load_options, save_options
from tonspur.gui.theme import Text
from tonspur.gui.widgets import Label, PillButton, RoundButton, Separator

logger = logging.getLogger(__name__)

MODEL = "TS · 1"
"""Model designation in the header; not a version number."""

_DWMWA_CAPTION_COLOR = 35


def set_caption_color(window: QWidget, value: str) -> bool:
    """Colour the native title bar (Windows 11). False where that is not possible."""
    if sys.platform != "win32" or QGuiApplication.platformName() != "windows":
        return False
    color = QColor(value)
    colorref = ctypes.c_uint32(color.red() | color.green() << 8 | color.blue() << 16)
    try:
        result = ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(int(window.winId())),
            _DWMWA_CAPTION_COLOR,
            ctypes.byref(colorref),
            ctypes.sizeof(colorref),
        )
    except (AttributeError, OSError):
        logger.debug("Title bar colour not available", exc_info=True)
        return False
    return bool(result == 0)


def files_text(count: int) -> str:
    return "1 Datei konvertieren" if count == 1 else f"{count} Dateien konvertieren"


class InfoPopup(QFrame):
    """The small field behind the "i" button: model and version."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("infoPopup")
        self.title = Label(f"TONSPUR {MODEL}", Text.INFO)
        self.version = Label(f"Version {version('tonspur')}", Text.SMALL, "muted")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(2)
        layout.addWidget(self.title)
        layout.addWidget(self.version)
        self.hide()


class MainWindow(QMainWindow):
    def __init__(
        self, session: Session | None = None, *, settings: QSettings | None = None
    ) -> None:
        """``settings`` remembers the export settings between runs; without it the
        window starts with the session's and stores nothing."""
        super().__init__()
        self.session = session if session is not None else Session()
        self._settings = settings
        if settings is not None:
            self.session.set_options(load_options(settings))
        self._selected: int | None = None

        self.setWindowTitle("Tonspur")
        self.setMinimumSize(theme.MIN_WIDTH, theme.MIN_HEIGHT - theme.TITLE_BAR_HEIGHT)
        self.resize(self.minimumSize())
        self.setAcceptDrops(True)

        central = QWidget()
        central.setObjectName("window")
        central.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setCentralWidget(central)
        self._central = central
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_header())
        root.addLayout(_inset(Separator()))
        root.addWidget(self._build_main(), 1)
        root.addLayout(_inset(Separator()))
        root.addWidget(self._build_footer())

        self.info_popup = InfoPopup(central)
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

        self.session.jobChanged.connect(self._on_job_changed)
        self.session.statusChanged.connect(self._on_status_changed)
        self.session.metadataChanged.connect(self._on_metadata_changed)
        self.metadata_tab.set_wav_target(self.session.options.format is AudioFormat.WAV)
        self._refresh_queue()
        self._on_status_changed(self.session.status())
        self._show_selected()

    # --- Construction -------------------------------------------------------

    def _build_header(self) -> QWidget:
        header = QWidget()
        header.setFixedHeight(theme.HEADER_HEIGHT)
        self.wordmark = Label("TONSPUR", Text.WORDMARK)
        self.model = Label(MODEL, Text.MODEL, "muted")
        self.info_button = RoundButton("i", size=theme.INFO_BUTTON, style=Text.INFO, checkable=True)
        self.info_button.setToolTip("Über Tonspur")
        self.info_button.toggled.connect(self._toggle_info)
        layout = QHBoxLayout(header)
        layout.setContentsMargins(theme.MARGIN, 0, theme.MARGIN, 0)
        layout.setSpacing(12)
        layout.addWidget(self.wordmark, 0, Qt.AlignmentFlag.AlignVCenter)
        # Both words stand on one baseline: the smaller one is pushed down a little.
        model_box = QVBoxLayout()
        model_box.addSpacing(8)
        model_box.addWidget(self.model)
        layout.addLayout(model_box)
        layout.setAlignment(model_box, Qt.AlignmentFlag.AlignVCenter)
        layout.addStretch(1)
        layout.addWidget(self.info_button)
        return header

    def _build_main(self) -> QWidget:
        main = QWidget()
        self.queue_panel = QueuePanel()
        self.queue_panel.selected.connect(self.select)
        self.queue_panel.addRequested.connect(self._choose_files)

        self.file_header = FileHeader()
        self.waveform = WaveformPlaceholder()
        self.timeline = Timeline()
        self.tab_bar = TabBar(["EXPORT", "METADATEN & COVER"])
        self.export_tab = ExportTab(self.session.options)
        self.export_tab.optionsChanged.connect(self._on_options_changed)
        self.metadata_tab = MetadataTab()
        self.metadata_tab.tagsEdited.connect(self._on_tags_edited)
        self.metadata_tab.replaceCoverRequested.connect(self._choose_cover)
        self.metadata_tab.searchRequested.connect(self._search_again)
        self.tabs = QStackedWidget()
        self.tabs.addWidget(self.export_tab)
        self.tabs.addWidget(self.metadata_tab)
        self.tabs.setFixedHeight(theme.TAB_CONTENT_HEIGHT)
        self.tab_bar.currentChanged.connect(self.tabs.setCurrentIndex)

        right = QVBoxLayout()
        right.setSpacing(0)
        right.addWidget(self.file_header)
        right.addSpacing(theme.SECTION_HEAD_GAP)
        right.addWidget(self.waveform)
        right.addSpacing(8)
        right.addWidget(self.timeline)
        right.addSpacing(18)
        right.addWidget(self.tab_bar)
        right.addSpacing(20)
        right.addWidget(self.tabs)
        right.addStretch(1)

        layout = QHBoxLayout(main)
        layout.setContentsMargins(theme.MARGIN, theme.MARGIN, theme.MARGIN, 0)
        layout.setSpacing(theme.MARGIN)
        layout.addWidget(self.queue_panel)
        layout.addLayout(right, 1)  # additional width goes to the right column
        return main

    def _build_footer(self) -> QWidget:
        footer = QWidget()
        footer.setFixedHeight(theme.FOOTER_HEIGHT)
        self.local_note = Label("LOKAL · KEIN UPLOAD", Text.HEADING, "muted")
        self.main_button = PillButton(files_text(0), PillButton.Kind.MAIN)
        self.main_button.clicked.connect(self._on_main_button)
        layout = QHBoxLayout(footer)
        layout.setContentsMargins(theme.MARGIN, 0, theme.MARGIN, 0)
        layout.addWidget(self.local_note)
        layout.addStretch(1)
        layout.addWidget(self.main_button)
        return footer

    # --- Selection and display ----------------------------------------------

    def selected_job(self) -> int | None:
        return self._selected

    def select(self, job_id: int) -> None:
        if job_id != self._selected:
            self._selected = job_id
            self._refresh_queue()
            self._show_selected()

    def add_files(self, paths: list[Path]) -> list[int]:
        """Add files or folders and select the first new one."""
        try:
            ids = self.session.add(paths)
        except TonspurError as exc:
            self._warn(str(exc))
            return []
        if ids:
            self._selected = ids[0]
        self._refresh_queue()
        self._show_selected()
        return ids

    def _refresh_queue(self) -> None:
        self.queue_panel.set_jobs(self.session.jobs(), self._selected)
        self._refresh_main_button()

    def _refresh_main_button(self) -> None:
        if self.session.is_converting():
            self.main_button.setText("Abbrechen")
            self.main_button.setEnabled(True)
            return
        count = self.session.pending_count()
        self.main_button.setText(files_text(count))
        self.main_button.setEnabled(count > 0)

    def _show_selected(self) -> None:
        if self._selected is None:
            self.file_header.set_file(None, None)
            self.timeline.set_duration(None)
            self.metadata_tab.show_metadata(None)
            return
        job = self.session.job(self._selected)
        duration = job.info.duration if job.info is not None else None
        self.file_header.set_file(job.source.name, duration)
        self.timeline.set_duration(duration)
        self.metadata_tab.show_metadata(self.session.metadata(self._selected))

    # --- Session signals ----------------------------------------------------

    def _on_job_changed(self, job: JobSnapshot) -> None:
        self._refresh_queue()
        if job.id == self._selected:
            duration = job.info.duration if job.info is not None else None
            self.file_header.set_file(job.source.name, duration)
            self.timeline.set_duration(duration)

    def _on_status_changed(self, status: QueueStatus) -> None:
        self.queue_panel.set_status(status)
        if status.phase is not QueuePhase.CONVERTING:
            self._refresh_main_button()

    def _on_metadata_changed(self, job_id: int) -> None:
        if job_id == self._selected:
            self.metadata_tab.show_metadata(self.session.metadata(job_id))

    # --- User actions -------------------------------------------------------

    def _on_options_changed(self, options: ExportOptions) -> None:
        self.session.set_options(options)
        if self._settings is not None:
            save_options(self._settings, options)
        self.metadata_tab.set_wav_target(options.format is AudioFormat.WAV)

    def _on_tags_edited(self, tags: object) -> None:
        if self._selected is not None:
            self.session.edit_tags(self._selected, self.metadata_tab.tags())

    def _search_again(self) -> None:
        if self._selected is not None:
            self.session.search_again(self._selected)

    def _on_main_button(self) -> None:
        if self.session.is_converting():
            self.session.cancel()
            return
        try:
            self.session.convert()
        except TonspurError as exc:
            self._warn(str(exc))
        self._refresh_main_button()

    def _choose_files(self) -> None:
        patterns = " ".join(f"*{extension}" for extension in sorted(INPUT_EXTENSIONS))
        names, _ = QFileDialog.getOpenFileNames(
            self, "Dateien hinzufügen", "", f"Audio und Video ({patterns});;Alle Dateien (*)"
        )
        if names:
            self.add_files([Path(name) for name in names])

    def _choose_cover(self) -> None:
        if self._selected is None:
            return
        name, _ = QFileDialog.getOpenFileName(
            self, "Cover ersetzen", "", "Bilder (*.jpg *.jpeg *.png)"
        )
        if not name:
            return
        try:
            self.session.set_own_cover(self._selected, Path(name))
        except TonspurError as exc:
            self._warn(str(exc))

    def _warn(self, message: str) -> None:
        QMessageBox.warning(self, "Tonspur", message)

    # --- Info popup ---------------------------------------------------------

    def _toggle_info(self, visible: bool) -> None:
        if visible:
            self.info_popup.adjustSize()
            self._place_info()
            self.info_popup.raise_()
        self.info_popup.setVisible(visible)

    def _place_info(self) -> None:
        button = self.info_button
        below = button.mapTo(self._central, QPoint(button.width(), button.height() + 8))
        self.info_popup.move(below.x() - self.info_popup.width(), below.y())

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        # A click anywhere else closes the info field.
        if (
            event.type() is QEvent.Type.MouseButtonPress
            and isinstance(event, QMouseEvent)
            and self.info_button.isChecked()
            and isinstance(watched, QWidget)
            and watched.window() is self
            and watched is not self.info_button
            and not self.info_popup.isAncestorOf(watched)
            and watched is not self.info_popup
        ):
            self.info_button.setChecked(False)
        return super().eventFilter(watched, event)

    # --- Window events ------------------------------------------------------

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        set_caption_color(self, theme.CAPTION)

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.info_popup.isVisible():
            self._place_info()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            self.add_files(paths)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self.session.close()
        super().closeEvent(event)


def _inset(widget: QWidget) -> QHBoxLayout:
    """``widget`` with the window margin on both sides."""
    layout = QHBoxLayout()
    layout.setContentsMargins(theme.MARGIN, 0, theme.MARGIN, 0)
    layout.addWidget(widget)
    return layout
