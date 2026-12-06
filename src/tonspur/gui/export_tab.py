"""Tab "Export": format, quality, loudness normalisation and tempo
(docs/design.md, "Reiter „Export“")."""

from dataclasses import replace

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QVBoxLayout, QWidget

from tonspur.core.convert import semitones
from tonspur.core.formats import FORMATS, QUALITY_LEVELS, AudioFormat
from tonspur.core.i18n import N_, _, decimal
from tonspur.gui import theme
from tonspur.gui.session import ExportOptions
from tonspur.gui.theme import Text
from tonspur.gui.widgets import (
    Badge,
    Label,
    PillButton,
    RoundButton,
    Separator,
    Switch,
    TempoDial,
    set_tone,
    translated,
)

# Only marked; translated where they are shown (tonspur.core.i18n).
LOSSLESS_HINT = N_("verlustfrei, kein Regler nötig")
APPLY_TO_ALL = N_("Auf alle anwenden")
APPLY_TO_ALL_TIP = N_("Überträgt diese Export-Einstellungen auf alle Zeilen der Warteschlange")
ORIGINAL_TEMPO_NOTE = N_("Originaltempo\nMitte setzt zurück")  # two lines on purpose
MONO_HINT = N_("Mono: nicht möglich")
NOT_STEREO_HINT = N_("Kein Stereo: nicht möglich")
VOCAL_HINT_TIP = N_(
    "Gesang entfernen braucht eine Stereodatei. Diese Datei wird ohne die "
    "Gesangsentfernung abgespielt und konvertiert."
)


def format_tempo(tempo: float) -> str:
    return f"{decimal(tempo, 2)}×"


def tempo_note(tempo: float) -> str:
    if tempo == 1.0:
        return _(ORIGINAL_TEMPO_NOTE)
    change = decimal(semitones(tempo), 1, sign=True)
    return _("Tonhöhe {change} Halbtöne").format(change=change)


def _column(heading: str) -> tuple[QWidget, QVBoxLayout]:
    """A column of the tab under ``heading`` (German, marked with N_)."""
    column = QWidget()
    layout = QVBoxLayout(column)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)
    layout.addWidget(translated(Label("", Text.HEADING, "muted"), heading))
    layout.addSpacing(10)
    return column, layout


class ExportTab(QWidget):
    """Shows and edits the ExportOptions of the selected row."""

    optionsChanged = Signal(object)  # noqa: N815 (ExportOptions)
    applyToAllRequested = Signal()  # noqa: N815

    def __init__(self, options: ExportOptions) -> None:
        super().__init__()
        self.setObjectName("exportTab")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self._options = options
        self._showing = False  # True while the widgets are set from outside
        self._source_channels: int | None = None

        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self._build_format(), 0, Qt.AlignmentFlag.AlignTop)
        row.addStretch(1)
        row.addSpacing(20)
        row.addWidget(self._build_quality())  # full height: its button stands at the foot
        row.addStretch(1)
        row.addSpacing(20)
        row.addWidget(self._build_tempo(), 0, Qt.AlignmentFlag.AlignTop)
        self._show(options)

    def retranslate(self) -> None:
        """Set the texts that depend on the settings anew, in the current language."""
        self._showing = True
        try:
            self._show(self._options)
        finally:
            self._showing = False

    def options(self) -> ExportOptions:
        return self._options

    def set_options(self, options: ExportOptions) -> None:
        """Show other settings, e.g. those of the row that was just selected. Nothing
        is reported as changed."""
        if options != self._options:
            self._options = options
            self._showing = True
            try:
                self._show(options)
            finally:
                self._showing = False

    # --- Columns ------------------------------------------------------------

    def _build_format(self) -> QWidget:
        column, layout = _column(N_("FORMAT"))
        self.format_buttons: dict[AudioFormat, PillButton] = {}
        self._format_group = QButtonGroup(self)
        pills = QHBoxLayout()
        pills.setSpacing(9)
        was_lossless = False
        for fmt, spec in FORMATS.items():
            if spec.lossless and not was_lossless:
                # The line separates lossy from lossless formats.
                self.format_separator = Separator(Qt.Orientation.Vertical)
                self.format_separator.setFixedHeight(24)
                pills.addSpacing(3)
                pills.addWidget(self.format_separator, 0, Qt.AlignmentFlag.AlignVCenter)
                pills.addSpacing(3)
            was_lossless = spec.lossless
            button = PillButton(spec.label)
            self.format_buttons[fmt] = button
            self._format_group.addButton(button)
            button.clicked.connect(lambda _=False, fmt=fmt: self._change(format=fmt))
            pills.addWidget(button)
        pills.addStretch(1)
        layout.addLayout(pills)
        layout.addSpacing(28)

        self.normalize_switch = Switch()
        self.normalize_switch.toggled.connect(lambda on: self._change(normalize=on))
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addWidget(translated(Label("", Text.BODY), N_("Lautstärke normalisieren")))
        texts.addWidget(translated(Label("", Text.SMALL, "muted"), N_("EBU R128, zwei Durchgänge")))
        switch_row = QHBoxLayout()
        switch_row.setSpacing(12)
        switch_row.addWidget(self.normalize_switch, 0, Qt.AlignmentFlag.AlignVCenter)
        switch_row.addLayout(texts)
        switch_row.addStretch(1)
        layout.addLayout(switch_row)
        layout.addSpacing(12)

        self.vocals_switch = Switch()
        self.vocals_switch.toggled.connect(lambda on: self._change(remove_vocals=on))
        vocal_texts = QVBoxLayout()
        vocal_texts.setSpacing(2)
        vocal_texts.addWidget(translated(Label("", Text.BODY), N_("Gesang entfernen")))
        vocal_texts.addWidget(
            translated(Label("", Text.SMALL, "muted"), N_("Center-Kanal, nur Stereo"))
        )
        self.vocals_hint = translated(Badge(_(MONO_HINT)), tip=VOCAL_HINT_TIP)
        policy = self.vocals_hint.sizePolicy()
        policy.setRetainSizeWhenHidden(True)  # nothing moves when the hint appears
        self.vocals_hint.setSizePolicy(policy)
        vocals_row = QHBoxLayout()
        vocals_row.setSpacing(12)
        vocals_row.addWidget(self.vocals_switch, 0, Qt.AlignmentFlag.AlignVCenter)
        vocals_row.addLayout(vocal_texts)
        vocals_row.addWidget(self.vocals_hint, 0, Qt.AlignmentFlag.AlignVCenter)
        vocals_row.addStretch(1)
        layout.addLayout(vocals_row)
        layout.addStretch(1)
        return column

    def _build_quality(self) -> QWidget:
        column, layout = _column(N_("QUALITÄT in kbit/s"))
        self.quality_buttons: dict[int, RoundButton] = {}
        self._quality_group = QButtonGroup(self)
        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        for level in QUALITY_LEVELS:
            button = RoundButton(str(level), size=theme.ROUND_BUTTON, checkable=True)
            self.quality_buttons[level] = button
            self._quality_group.addButton(button)
            button.clicked.connect(lambda _=False, level=level: self._change(quality=level))
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        layout.addSpacing(14)
        self.lossless_hint = translated(Badge(), LOSSLESS_HINT)
        policy = self.lossless_hint.sizePolicy()
        policy.setRetainSizeWhenHidden(True)  # nothing moves when the hint appears
        self.lossless_hint.setSizePolicy(policy)
        layout.addWidget(self.lossless_hint)
        layout.addStretch(1)
        # At the foot of the tab, level with the lower switch.
        self.apply_button = translated(
            PillButton("", PillButton.Kind.ACTION), APPLY_TO_ALL, tip=APPLY_TO_ALL_TIP
        )
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.applyToAllRequested)
        layout.addWidget(self.apply_button)
        layout.addSpacing(4)
        return column

    def _build_tempo(self) -> QWidget:
        column, layout = _column(N_("TEMPO"))
        self.tempo_dial = TempoDial()
        self.tempo_dial.tempoChanged.connect(lambda tempo: self._change(tempo=tempo))
        self.tempo_value = Label("", Text.VALUE)
        self.tempo_note = Label("", Text.SMALL, "muted")
        self.tempo_note.setWordWrap(True)
        self.tempo_note.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.tempo_note.setFixedHeight(2 * self.tempo_note.fontMetrics().lineSpacing() + 2)
        readout = QWidget()
        readout.setFixedWidth(theme.TEMPO_READOUT_WIDTH)  # the dial stays put while turning
        texts = QVBoxLayout(readout)
        texts.setContentsMargins(0, 0, 0, 0)
        texts.setSpacing(2)
        texts.addWidget(self.tempo_value)
        texts.addWidget(self.tempo_note)
        row = QHBoxLayout()
        row.setSpacing(18)
        row.addWidget(self.tempo_dial, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(readout, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(row)
        layout.addStretch(1)
        return column

    # --- State --------------------------------------------------------------

    def set_source_channels(self, channels: int | None) -> None:
        """Number of channels of the selected file (None = unknown or no file); decides
        whether the hint next to "Gesang entfernen" is needed."""
        self._source_channels = channels
        self._show_vocals_hint()

    def _show_vocals_hint(self) -> None:
        channels = self._source_channels
        self.vocals_hint.setText(_(MONO_HINT if channels == 1 else NOT_STEREO_HINT))
        self.vocals_hint.setVisible(
            self._options.remove_vocals and channels is not None and channels != 2
        )

    def _change(self, **changes: object) -> None:
        if self._showing:
            return
        options = replace(self._options, **changes)  # type: ignore[arg-type]
        if options != self._options:
            self._options = options
            self._show(options)
            self.optionsChanged.emit(options)

    def _show(self, options: ExportOptions) -> None:
        self.format_buttons[options.format].setChecked(True)
        self.quality_buttons[options.quality].setChecked(True)
        for button in self.quality_buttons.values():
            button.setEnabled(not options.lossless)
        self.lossless_hint.setVisible(options.lossless)
        self.normalize_switch.setChecked(options.normalize)
        self.vocals_switch.setChecked(options.remove_vocals)
        self._show_vocals_hint()
        self.tempo_dial.setTempo(options.tempo)
        self.tempo_value.setText(format_tempo(options.tempo))
        set_tone(self.tempo_value, "ink" if options.tempo == 1.0 else "accent")
        self.tempo_note.setText(tempo_note(options.tempo))
