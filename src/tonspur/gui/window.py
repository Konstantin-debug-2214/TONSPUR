"""The main window (docs/design.md): header, queue on the left, the selected file with
its tabs on the right, footer with the main button."""

import ctypes
import logging
import sys
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPoint, QSettings, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QGuiApplication,
    QKeySequence,
    QMouseEvent,
    QResizeEvent,
    QShortcut,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QMainWindow,
    QMenu,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from tonspur.core import i18n
from tonspur.core.errors import TonspurError
from tonspur.core.formats import INPUT_EXTENSIONS, AudioFormat
from tonspur.core.i18n import N_, _, ngettext
from tonspur.core.jobs import JobSnapshot, QueuePhase, QueueStatus
from tonspur.core.preview import Preview
from tonspur.gui import theme
from tonspur.gui.export_tab import ExportTab
from tonspur.gui.file_panel import FileHeader, TabBar
from tonspur.gui.language import switch_language
from tonspur.gui.metadata_tab import MetadataTab
from tonspur.gui.player import PlaybackError, Player
from tonspur.gui.queue_panel import QueuePanel
from tonspur.gui.session import ExportOptions, Session
from tonspur.gui.settings import (
    load_language,
    load_online_search,
    load_options,
    load_out_dir,
    save_language,
    save_online_search,
    save_options,
    save_out_dir,
)
from tonspur.gui.shell import move_to_trash, reveal_in_folder
from tonspur.gui.theme import Text
from tonspur.gui.waveform_view import LOADING, UNAVAILABLE, Timeline, WaveformView
from tonspur.gui.widgets import (
    Icon,
    Label,
    PillButton,
    RoundButton,
    Separator,
    Switch,
    retranslate,
    translated,
)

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
        logger.debug("Title bar color not available", exc_info=True)
        return False
    return bool(result == 0)


# Texts are only marked here and translated where they are shown (tonspur.core.i18n).
LOCAL_NOTE = N_("LOKALE VERARBEITUNG · KEIN UPLOAD")
ONLINE_SEARCH = N_("ONLINE-SUCHE")
ONLINE_TIP = N_(
    "Sucht Tags und Cover bei MusicBrainz, AcoustID und im Cover Art Archive.\n"
    "Aus: Tonspur verbindet sich nicht mit dem Internet."
)
_ONLINE_GAP = 24  # between the footer note and the switch
_SWITCH_LABEL_GAP = 10

TARGET_NEXT_TO_SOURCE = N_("ZIEL: NEBEN ORIGINAL")
CHOOSE_TARGET_ACTION = N_("Ordner wählen …")
RESET_TARGET_ACTION = N_("Neben Original")
_TARGET_NAME_LENGTH = 28  # longer folder names are shortened in the pill


def target_text(out_dir: Path | None) -> str:
    """Text of the target pill in the footer."""
    if out_dir is None:
        return _(TARGET_NEXT_TO_SOURCE)
    name = out_dir.name or str(out_dir)  # a drive like D:\ has no name
    if len(name) > _TARGET_NAME_LENGTH:
        name = name[: _TARGET_NAME_LENGTH - 1].rstrip() + "…"
    return _("ZIEL: {folder}").format(folder=name)


CLIP_SUFFIX = N_(" · Ausschnitt")
"""Behind the name of the original in the file header while a clip is selected."""


def files_text(count: int) -> str:
    return ngettext("{count} Datei konvertieren", "{count} Dateien konvertieren", count).format(
        count=count
    )


INFO_TIP = N_("Über Tonspur")
LICENSE_NOTE = N_("Freie Software unter der GPL-3.0 oder später")
SETTINGS_TIP = N_("Einstellungen")
LANGUAGE_HEADING = N_("SPRACHE")
SYSTEM_LANGUAGE_CHOICE = N_("SYSTEM")
SYSTEM_LANGUAGE_TIP = N_("Die Sprache von Windows")


def environment_note(language: str | None) -> str:
    """The hint in the settings that TONSPUR_LANG decides the language; "" if unset."""
    if language is None:
        return ""
    return _("{variable}={value} ist gesetzt und hat Vorrang.").format(
        variable=i18n.LANG_ENV, value=language
    )


class InfoPopup(QFrame):
    """The small field behind the "i" button: model, version and license."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("infoPopup")
        self.title = Label(f"TONSPUR {MODEL}", Text.INFO)
        self.version = Label("", Text.SMALL, "muted")
        self.license = translated(Label("", Text.SMALL, "muted"), LICENSE_NOTE)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(2)
        layout.addWidget(self.title)
        layout.addWidget(self.version)
        layout.addWidget(self.license)
        self.retranslate()
        self.hide()

    def retranslate(self) -> None:
        self.version.setText(_("Version {version}").format(version=version("tonspur")))


class SettingsPopup(QFrame):
    """The small field behind the gear button, in the style of the info field. For now
    one setting: the language of the interface, "SYSTEM" (that of Windows) or one of
    the languages, each named in its own language."""

    languageChosen = Signal(object)  # noqa: N815 (language code, None = SYSTEM)

    def __init__(self, parent: QWidget, choice: str | None) -> None:
        super().__init__(parent)
        self.setObjectName("infoPopup")  # the same look
        self.heading = translated(Label("", Text.HEADING, "muted"), LANGUAGE_HEADING)
        self.language_buttons: dict[str | None, PillButton] = {
            None: translated(PillButton(""), SYSTEM_LANGUAGE_CHOICE, tip=SYSTEM_LANGUAGE_TIP)
        }
        for code in i18n.available_languages():
            self.language_buttons[code] = PillButton(i18n.native_name(code))
        self._group = QButtonGroup(self)
        pills = QHBoxLayout()
        pills.setSpacing(9)
        for option, button in self.language_buttons.items():
            self._group.addButton(button)
            button.clicked.connect(lambda _=False, code=option: self.languageChosen.emit(code))
            pills.addWidget(button)
        self.environment_note = Label("", Text.SMALL, "accent")
        self.environment_note.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 14)
        layout.setSpacing(0)
        layout.addWidget(self.heading)
        layout.addSpacing(10)
        layout.addLayout(pills)
        layout.addSpacing(8)
        layout.addWidget(self.environment_note)
        self.set_choice(choice)
        self.retranslate()
        self.hide()

    def choice(self) -> str | None:
        return next(code for code, button in self.language_buttons.items() if button.isChecked())

    def set_choice(self, language: str | None) -> None:
        self.language_buttons[language].setChecked(True)

    def retranslate(self) -> None:
        """The hint on TONSPUR_LANG, which only shows while the variable is set."""
        note = environment_note(i18n.environment_language())
        self.environment_note.setText(note)
        self.environment_note.setVisible(bool(note))
        # The hint wraps within the width of the pills.
        width = sum(button.sizeHint().width() for button in self.language_buttons.values())
        self.environment_note.setFixedWidth(width + 9 * (len(self.language_buttons) - 1))


class MainWindow(QMainWindow):
    def __init__(
        self, session: Session | None = None, *, settings: QSettings | None = None
    ) -> None:
        """``settings`` remembers the export settings between runs; without it the
        window starts with the session's and stores nothing."""
        super().__init__()
        self.session = session if session is not None else Session()
        self._settings = settings
        language_choice: str | None = None  # the language of Windows
        if settings is not None:
            self.session.set_options(load_options(settings))
            self.session.set_out_dir(load_out_dir(settings))
            self.session.set_online_search(load_online_search(settings))
            language_choice = load_language(settings)
        self._selected: int | None = None
        self._shown_duration: float | None = None
        self._position: float | None = None  # playback position, seconds of the source
        self._preview_request: int | None = None  # preview being rendered for playback
        self.player = Player(self)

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
        self.settings_popup = SettingsPopup(central, language_choice)
        self.settings_popup.languageChosen.connect(self.set_language)
        # Each round button in the header opens its field; only one is open at a time.
        self._popups: dict[RoundButton, QFrame] = {
            self.settings_button: self.settings_popup,
            self.info_button: self.info_popup,
        }
        for button in self._popups:
            button.toggled.connect(lambda on, button=button: self._toggle_popup(button, on))
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

        self.session.jobChanged.connect(self._on_job_changed)
        self.session.statusChanged.connect(self._on_status_changed)
        self.session.metadataChanged.connect(self._on_metadata_changed)
        self.session.waveformChanged.connect(self._on_waveform_changed)
        self.session.previewReady.connect(self._on_preview_ready)
        self.session.previewFailed.connect(self._on_preview_failed)
        self.player.playingChanged.connect(self._refresh_play_button)
        self.player.positionChanged.connect(self._on_position_changed)
        self.player.finished.connect(self._on_playback_finished)
        self.play_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        self.play_shortcut.activated.connect(self.toggle_playback)
        self.restart_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Home), self)
        self.restart_shortcut.activated.connect(self.restart_playback)
        self.remove_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete), self)
        self.remove_shortcut.activated.connect(self.remove_selected)
        self._refresh_queue()
        self._on_status_changed(self.session.status())
        self._show_selected()

    # --- Construction -------------------------------------------------------

    def _build_header(self) -> QWidget:
        header = QWidget()
        header.setFixedHeight(theme.HEADER_HEIGHT)
        self.wordmark = Label("TONSPUR", Text.WORDMARK)
        self.model = Label(MODEL, Text.MODEL, "muted")
        # Two round buttons of the same size and style: the settings, then the info.
        self.settings_button = translated(
            RoundButton(
                size=theme.INFO_BUTTON, icon=Icon.GEAR, icon_color=theme.INK, checkable=True
            ),
            tip=SETTINGS_TIP,
        )
        self.info_button = translated(
            RoundButton("i", size=theme.INFO_BUTTON, style=Text.INFO, checkable=True),
            tip=INFO_TIP,
        )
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
        layout.addWidget(self.settings_button)
        layout.addSpacing(theme.HEADER_BUTTON_GAP - layout.spacing())
        layout.addWidget(self.info_button)
        return header

    def _build_main(self) -> QWidget:
        main = QWidget()
        self.queue_panel = QueuePanel()
        self.queue_panel.selected.connect(self.select)
        self.queue_panel.addRequested.connect(self._choose_files)
        self.queue_panel.clipRequested.connect(self.make_clip)
        self.queue_panel.revealRequested.connect(self._reveal)
        self.queue_panel.removeRequested.connect(self.remove_row)
        self.queue_panel.removeDoneRequested.connect(self.remove_done)
        self.queue_panel.clearRequested.connect(self.clear_queue)
        self.queue_panel.deleteFileRequested.connect(self.delete_file)

        self.file_header = FileHeader()
        self.file_header.play_button.clicked.connect(self.toggle_playback)
        self.file_header.restart_button.clicked.connect(self.restart_playback)
        self.waveform = WaveformView()
        self.waveform.trimChanged.connect(self._on_trim_changed)
        self.waveform.seekRequested.connect(self._on_seek_requested)
        self.timeline = Timeline()
        self.tab_bar = TabBar([N_("EXPORT"), N_("METADATEN & COVER")])
        self.export_tab = ExportTab(self.session.options)
        self.export_tab.optionsChanged.connect(self._on_options_changed)
        self.export_tab.applyToAllRequested.connect(self.apply_to_all)
        self.metadata_tab = MetadataTab()
        self.metadata_tab.tagsEdited.connect(self._on_tags_edited)
        self.metadata_tab.replaceCoverRequested.connect(self._choose_cover)
        self.metadata_tab.searchRequested.connect(self._search_again)
        self.metadata_tab.set_online_search(self.session.online_search)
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
        self.local_note = translated(Label("", Text.HEADING, "muted"), LOCAL_NOTE)

        # Off by default: without it, Tonspur opens no network connection at all.
        self.online_switch = translated(Switch(), tip=ONLINE_TIP)
        self.online_switch.setChecked(self.session.online_search)
        self.online_switch.toggled.connect(self.set_online_search)
        self.online_label = translated(
            Label("", Text.HEADING, "muted"), ONLINE_SEARCH, tip=ONLINE_TIP
        )

        self.main_button = PillButton(files_text(0), PillButton.Kind.MAIN)
        self.main_button.clicked.connect(self._on_main_button)

        # Where the converted files go; a click offers to choose a folder or to go
        # back to "next to the original".
        self.target_button = PillButton(_(TARGET_NEXT_TO_SOURCE), PillButton.Kind.QUIET)
        self.target_button.clicked.connect(self._show_target_menu)
        self.target_menu = QMenu(self)
        self.choose_target_action = QAction(_(CHOOSE_TARGET_ACTION), self.target_menu)
        self.choose_target_action.triggered.connect(self._choose_target_folder)
        self.reset_target_action = QAction(_(RESET_TARGET_ACTION), self.target_menu)
        self.reset_target_action.triggered.connect(lambda: self.set_target_folder(None))
        self.target_menu.addAction(self.choose_target_action)
        self.target_menu.addAction(self.reset_target_action)
        self._show_target()

        layout = QHBoxLayout(footer)
        layout.setContentsMargins(theme.MARGIN, 0, theme.MARGIN, 0)
        layout.setSpacing(14)
        layout.addWidget(self.local_note)
        layout.addSpacing(_ONLINE_GAP - layout.spacing())
        online = QHBoxLayout()
        online.setSpacing(_SWITCH_LABEL_GAP)
        online.addWidget(self.online_switch, 0, Qt.AlignmentFlag.AlignVCenter)
        online.addWidget(self.online_label)
        layout.addLayout(online)
        layout.addStretch(1)
        layout.addWidget(self.target_button)
        layout.addWidget(self.main_button)
        return footer

    # --- Selection and display ----------------------------------------------

    def selected_job(self) -> int | None:
        return self._selected

    def select(self, job_id: int) -> None:
        if job_id != self._selected:
            self._selected = job_id
            self._shown_duration = None
            self._reset_playback()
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
            self._shown_duration = None
            self._reset_playback()
        self._refresh_queue()
        self._show_selected()
        return ids

    def make_clip(self) -> int | None:
        """Turn the part between the markers of the selected file into a row of its
        own below it; the markers of the file go back to the whole length. Returns
        the id of the clip, None if there is nothing to cut."""
        if self._selected is None or not self.session.can_clip(self._selected):
            return None
        self._reset_playback()
        try:
            clip_id = self.session.add_clip(self._selected)
        except (TonspurError, ValueError) as exc:
            self._warn(str(exc))
            return None
        self._refresh_queue()
        self._show_selected()
        return clip_id

    def _refresh_queue(self) -> None:
        jobs = self.session.jobs()
        trims = {job.id: self.session.trim(job.id) for job in jobs if job.parent is not None}
        formats = {job.id: self.session.options_for(job.id).format for job in jobs}
        outputs = {job.id: self.session.outputs(job.id) for job in jobs}
        self.queue_panel.set_jobs(jobs, self._selected, trims, formats, outputs)
        self.export_tab.apply_button.setEnabled(len(jobs) > 1)
        self.queue_panel.clip_button.setEnabled(
            self._selected is not None and self.session.can_clip(self._selected)
        )
        self._refresh_main_button()

    def _refresh_main_button(self) -> None:
        if self.session.is_converting():
            self.main_button.setText(_("Abbrechen"))
            self.main_button.setEnabled(True)
            return
        count = self.session.pending_count()
        self.main_button.setText(files_text(count))
        self.main_button.setEnabled(count > 0)

    def _show_selected(self) -> None:
        # The export tab shows the settings of the selected row; without one those
        # that the next file starts with.
        options = (
            self.session.options_for(self._selected)
            if self._selected is not None
            else self.session.options
        )
        self.export_tab.set_options(options)
        self.metadata_tab.set_wav_target(options.format is AudioFormat.WAV)
        if self._selected is None:
            self.file_header.set_file(None, None)
            self.waveform.set_file(None)
            self.timeline.set_duration(None)
            self.export_tab.set_source_channels(None)
            self.metadata_tab.show_metadata(None)
            return
        self._show_file(self.session.job(self._selected))
        self.metadata_tab.show_metadata(self.session.metadata(self._selected))

    def _show_file(self, job: JobSnapshot) -> None:
        """File header, waveform and timeline of the selected file."""
        playable = job.info is not None and job.info.audio is not None
        duration = job.info.duration if job.info is not None and playable else None
        self.file_header.set_file(_file_title(job), duration)
        self.waveform.set_file(duration)
        self.timeline.set_duration(duration)
        self._shown_duration = duration
        start, end = self.session.trim(job.id)
        self.waveform.set_trim(start, end)
        self.timeline.set_trim(start, end)
        self._set_position(self._position)
        self.export_tab.set_source_channels(
            job.info.audio.channels if job.info is not None and job.info.audio is not None else None
        )
        self._show_waveform(job)

    def _show_waveform(self, job: JobSnapshot) -> None:
        shape = self.session.waveform(job.id)
        if shape is not None:
            self.waveform.set_waveform(shape)
        elif self.session.waveform_failed(job.id) or job.info is None or job.info.audio is None:
            self.waveform.set_waveform(None, _(UNAVAILABLE) if job.info is not None else "")
        else:
            self.waveform.set_waveform(None, _(LOADING))

    # --- Session signals ----------------------------------------------------

    def _on_job_changed(self, job: JobSnapshot) -> None:
        self._refresh_queue()
        duration = job.info.duration if job.info is not None else None
        # Only when the analysis arrives; progress reports must not reset anything.
        if job.id == self._selected and duration != self._shown_duration:
            self._show_file(job)

    def _on_status_changed(self, status: QueueStatus) -> None:
        self.queue_panel.set_status(status)
        if status.phase is not QueuePhase.CONVERTING:
            self._refresh_main_button()

    def _on_metadata_changed(self, job_id: int) -> None:
        if job_id == self._selected:
            self.metadata_tab.show_metadata(self.session.metadata(job_id))

    def _on_waveform_changed(self, job_id: int) -> None:
        if job_id == self._selected:
            self._show_waveform(self.session.job(job_id))

    # --- Preview playback ---------------------------------------------------

    def is_rendering_preview(self) -> bool:
        return self._preview_request is not None

    def toggle_playback(self) -> None:
        """Play the preview of the selected file, or stop it. The preview is rendered
        first if the file or its settings changed since the last time."""
        if self.player.is_playing() or self.is_rendering_preview():
            self._stop_playback()
        else:
            self._start_playback()

    def restart_playback(self) -> None:
        """Jump to the beginning of the preview, the start marker, and play at once."""
        if self._playable_job() is None:
            return
        self._stop_playback()
        self._set_position(None)
        self._start_playback()

    def _playable_job(self) -> JobSnapshot | None:
        if self._selected is None:
            return None
        job = self.session.job(self._selected)
        return job if job.info is not None and job.info.audio is not None else None

    def _start_playback(self) -> None:
        job = self._playable_job()
        if job is None:
            return
        preview = self.session.cached_preview(job.id)
        if preview is not None:
            self._play(preview)
        else:
            self._preview_request = self.session.request_preview(job.id)
            self._refresh_play_button()

    def _play(self, preview: Preview) -> None:
        try:
            self.player.play(preview, self._position)
        except PlaybackError as exc:
            self._warn(str(exc))

    def _stop_playback(self) -> None:
        """Stop playing or waiting for the preview; the position stays for the next
        start."""
        if self._preview_request is not None:
            self._preview_request = None
            self.session.cancel_preview()
        self.player.stop()
        self._refresh_play_button()

    def _reset_playback(self) -> None:
        self._stop_playback()
        self._set_position(None)

    def _set_position(self, seconds: float | None) -> None:
        self._position = seconds
        self.waveform.set_position(seconds)
        self.timeline.set_position(seconds)

    def _refresh_play_button(self) -> None:
        self.file_header.set_playback(
            playing=self.player.is_playing(), rendering=self.is_rendering_preview()
        )

    def _on_preview_ready(self, request: int, preview: Preview) -> None:
        if request == self._preview_request:
            self._preview_request = None
            self._play(preview)
            self._refresh_play_button()

    def _on_preview_failed(self, request: int, message: str) -> None:
        if request == self._preview_request:
            self._preview_request = None
            self._refresh_play_button()
            self._warn(message)

    def _on_position_changed(self, seconds: float) -> None:
        self._set_position(seconds)

    def _on_playback_finished(self) -> None:
        self._set_position(None)

    def _on_seek_requested(self, seconds: float) -> None:
        self._set_position(seconds)
        self.player.seek(seconds)

    def _on_trim_changed(self, start: float, end: float) -> None:
        if self._selected is None or self._shown_duration is None:
            return
        # The preview no longer fits; it is rendered anew at the next start.
        self._stop_playback()
        trim_start = start if start > 0 else None
        trim_end = end if end < self._shown_duration else None
        self.session.set_trim(self._selected, trim_start, trim_end)
        self.timeline.set_trim(trim_start, trim_end)
        self._refresh_queue()  # the clip button, and the name of a clip follows its markers
        if self._position is not None and not start <= self._position <= end:
            self._set_position(None)

    # --- User actions -------------------------------------------------------

    def _on_options_changed(self, options: ExportOptions) -> None:
        selected = self._selected
        previous = self.session.options_for(selected) if selected is not None else options
        heard = (options.tempo, options.normalize, options.remove_vocals)
        if heard != (previous.tempo, previous.normalize, previous.remove_vocals):
            self._stop_playback()  # what is heard would no longer be what is exported
        if selected is not None:
            self.session.set_job_options(selected, options)
        else:
            self.session.set_options(options)
        if self._settings is not None:
            save_options(self._settings, options)
        self.metadata_tab.set_wav_target(options.format is AudioFormat.WAV)
        self._refresh_queue()  # the format in the row, and a finished row counts again

    def apply_to_all(self) -> None:
        """Give every row the export settings that the tab shows."""
        self.session.apply_to_all(self.export_tab.options())
        self._refresh_queue()

    # --- Removing rows and deleting files -----------------------------------

    def remove_selected(self) -> None:
        if self._selected is not None:
            self.remove_row(self._selected)

    def remove_row(self, job_id: int) -> bool:
        """Take a row out of the queue; a conversion of it is cancelled first. An
        original with clips asks before, because they go with it. No file is deleted."""
        job = self.session.job(job_id)
        clips = len(self.session.clips_of(job_id))
        if clips:
            question = ngettext(
                "{name} aus der Warteschlange entfernen? Auch sein Ausschnitt wird entfernt.",
                "{name} aus der Warteschlange entfernen? Auch seine {count} Ausschnitte werden "
                "entfernt.",
                clips,
            ).format(name=job.source.name, count=clips)
            if not self._confirm(question, _("Entfernen")):
                return False
        self._forget_rows(lambda: self.session.remove(job_id))
        return True

    def remove_done(self) -> None:
        """Take every finished row out of the queue."""
        self._forget_rows(self.session.remove_done)

    def clear_queue(self) -> bool:
        """Take every row out of the queue, after asking; running conversions are
        cancelled. No file is deleted."""
        count = len(self.session.jobs())
        if not count:
            return False
        question = ngettext(
            "Warteschlange leeren? {count} Zeile wird entfernt. Originale und fertige Dateien "
            "bleiben erhalten.",
            "Warteschlange leeren? {count} Zeilen werden entfernt. Originale und fertige Dateien "
            "bleiben erhalten.",
            count,
        ).format(count=count)
        if self.session.is_converting():
            question += " " + _("Die laufende Konvertierung wird abgebrochen.")
        if not self._confirm(question, _("Leeren")):
            return False
        self._forget_rows(self.session.clear)
        return True

    def _forget_rows(self, remove: Callable[[], list[int]]) -> None:
        before = [job.id for job in self.session.jobs()]
        removed = remove()
        if self._selected in removed:
            # The row that moves up is selected, at the end the one before.
            self._reset_playback()
            left = [job_id for job_id in before if job_id not in removed]
            index = before.index(self._selected) - sum(
                job_id in removed for job_id in before[: before.index(self._selected)]
            )
            self._selected = left[min(index, len(left) - 1)] if left else None
            self._shown_duration = None
            self._show_selected()
        self._refresh_queue()

    def delete_file(self, job_id: int) -> bool:
        """Move the file a row has written last to the recycle bin, after asking; the
        row may be waiting to be converted again. Only files that Tonspur made itself;
        never a source file. A finished row whose file is gone waits again."""
        job = self.session.job(job_id)
        output = self.session.last_output(job_id)
        if output is None:
            return False
        if output.resolve() == job.source.resolve():
            return False  # cannot happen: a conversion never overwrites anything
        question = _("{name} in den Papierkorb verschieben?").format(name=output.name)
        if not self._confirm(question, _("Löschen")):
            return False
        if not move_to_trash(output):
            self._warn(
                _("{name} konnte nicht in den Papierkorb verschoben werden.").format(
                    name=output.name
                )
            )
            return False
        self.session.forget_output(job_id, output)
        self._refresh_queue()
        return True

    def _confirm(self, question: str, action: str) -> bool:
        box = QMessageBox(QMessageBox.Icon.Question, "Tonspur", question, parent=self)
        yes = box.addButton(action, QMessageBox.ButtonRole.AcceptRole)
        box.addButton(_("Abbrechen"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is yes

    def _on_tags_edited(self, tags: object) -> None:
        if self._selected is not None:
            self.session.edit_tags(self._selected, self.metadata_tab.tags())

    def set_online_search(self, on: bool) -> None:
        """Switch the online search on or off and remember it. Switched on, the files
        that have not been searched yet are searched now."""
        self.session.set_online_search(on)
        self.metadata_tab.set_online_search(on)
        if self.online_switch.isChecked() != on:
            self.online_switch.setChecked(on)  # reports back here, which changes nothing
        if self._settings is not None:
            save_online_search(self._settings, on)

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

    # --- Target folder ------------------------------------------------------

    def set_target_folder(self, out_dir: Path | None) -> None:
        """Write the converted files to ``out_dir``; None = next to each original."""
        self.session.set_out_dir(out_dir)
        if self._settings is not None:
            save_out_dir(self._settings, out_dir)
        self._show_target()

    def _show_target(self) -> None:
        out_dir = self.session.out_dir
        self.target_button.setText(target_text(out_dir))
        self.target_button.setToolTip(
            _("Konvertierte Dateien kommen nach {folder}").format(folder=out_dir)
            if out_dir is not None
            else _("Konvertierte Dateien kommen neben das Original")
        )
        self.reset_target_action.setEnabled(out_dir is not None)

    def _show_target_menu(self) -> None:
        above = QPoint(0, -self.target_menu.sizeHint().height() - 6)
        self.target_menu.popup(self.target_button.mapToGlobal(above))

    def _choose_target_folder(self) -> None:
        current = self.session.out_dir
        name = QFileDialog.getExistingDirectory(
            self, _("Zielordner wählen"), str(current) if current is not None else ""
        )
        if name:
            self.set_target_folder(Path(name))

    def _reveal(self, path: object) -> None:
        if isinstance(path, Path) and not reveal_in_folder(path):
            self._warn(_("{name} ist nicht mehr vorhanden.").format(name=path.name))

    def _choose_files(self) -> None:
        patterns = " ".join(f"*{extension}" for extension in sorted(INPUT_EXTENSIONS))
        filters = f"{_('Audio und Video')} ({patterns});;{_('Alle Dateien')} (*)"
        names, _filter = QFileDialog.getOpenFileNames(self, _("Dateien hinzufügen"), "", filters)
        if names:
            self.add_files([Path(name) for name in names])

    def _choose_cover(self) -> None:
        if self._selected is None:
            return
        name, _filter = QFileDialog.getOpenFileName(
            self, _("Cover ersetzen"), "", f"{_('Bilder')} (*.jpg *.jpeg *.png)"
        )
        if not name:
            return
        try:
            self.session.set_own_cover(self._selected, Path(name))
        except TonspurError as exc:
            self._warn(str(exc))

    def _warn(self, message: str) -> None:
        QMessageBox.warning(self, "Tonspur", message)

    # --- Language -----------------------------------------------------------

    def language_choice(self) -> str | None:
        """The language chosen in the settings; None = that of Windows."""
        return self.settings_popup.choice()

    def set_language(self, choice: str | None) -> None:
        """Choose the language of the interface (None = that of Windows) and remember it.
        The window changes at once, without a restart; conversions go on. TONSPUR_LANG,
        if set, still decides. Only the interface: the command line keeps to
        TONSPUR_LANG and the language of Windows."""
        self.settings_popup.set_choice(choice)
        if self._settings is not None:
            save_language(self._settings, choice)
        language = i18n.requested_language(choice)
        if language != i18n.language():
            switch_language(language)
            self.retranslate()

    def retranslate(self) -> None:
        """Show every text of the window in the current language: the fixed texts, the
        ones that depend on the state, and the errors and notices of the rows."""
        retranslate(self)  # every text set with translated()
        self.info_popup.retranslate()
        self.settings_popup.retranslate()
        self.tab_bar.retranslate()
        self.choose_target_action.setText(_(CHOOSE_TARGET_ACTION))
        self.reset_target_action.setText(_(RESET_TARGET_ACTION))
        self._show_target()
        self.export_tab.retranslate()
        self.metadata_tab.retranslate()
        self._refresh_queue()  # rows, their errors and notices, the main button
        self.queue_panel.set_status(self.session.status())
        self._refresh_play_button()
        if self._selected is not None:
            job = self.session.job(self._selected)
            self.file_header.set_file(_file_title(job), self._shown_duration)
            self._show_waveform(job)
        else:
            self.file_header.set_file(None, None)
        # Lay out the longer or shorter texts now, not only at the next turn of the loop.
        QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        for button, popup in self._popups.items():
            if button.isChecked():
                self._open_popup(button, popup)  # new size, same place

    # --- Settings and info popups -------------------------------------------

    def _toggle_popup(self, button: RoundButton, visible: bool) -> None:
        popup = self._popups[button]
        if visible:
            for other in self._popups:
                if other is not button:
                    other.setChecked(False)
            self._open_popup(button, popup)
        popup.setVisible(visible)

    def _open_popup(self, button: RoundButton, popup: QFrame) -> None:
        popup.adjustSize()
        self._place_popup(button, popup)
        popup.raise_()

    def _place_popup(self, button: RoundButton, popup: QFrame) -> None:
        """Below the buttons, flush right with the info button, the outer one."""
        right = self.info_button
        below = right.mapTo(self._central, QPoint(right.width(), button.height() + 8))
        popup.move(below.x() - popup.width(), below.y())

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        # A click anywhere else closes the open field.
        if (
            event.type() is QEvent.Type.MouseButtonPress
            and isinstance(event, QMouseEvent)
            and isinstance(watched, QWidget)
            and watched.window() is self
        ):
            for button, popup in self._popups.items():
                if (
                    button.isChecked()
                    and watched is not button
                    and watched is not popup
                    and not popup.isAncestorOf(watched)
                ):
                    button.setChecked(False)
        return super().eventFilter(watched, event)

    # --- Window events ------------------------------------------------------

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        set_caption_color(self, theme.CAPTION)

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        for button, popup in self._popups.items():
            if popup.isVisible():
                self._place_popup(button, popup)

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
        self._stop_playback()  # releases the preview file before its folder goes
        self.session.close()
        super().closeEvent(event)


def _file_title(job: JobSnapshot) -> str:
    """The name in the file header: that of the file, for a clip "<file> · Ausschnitt"."""
    return job.source.name + (_(CLIP_SUFFIX) if job.parent is not None else "")


def _inset(widget: QWidget) -> QHBoxLayout:
    """``widget`` with the window margin on both sides."""
    layout = QHBoxLayout()
    layout.setContentsMargins(theme.MARGIN, 0, theme.MARGIN, 0)
    layout.addWidget(widget)
    return layout
