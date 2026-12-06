"""Colours, fonts and spacing of the GUI (docs/design.md). The only place for them:
widgets take their look from here and from STYLESHEET, never from inline styles."""

import logging
from enum import Enum
from pathlib import Path

from PySide6.QtGui import QColor, QFont, QFontDatabase

logger = logging.getLogger(__name__)

# --- Colours -----------------------------------------------------------------

SURFACE = "#FFFFFF"  # window, inactive pills and buttons
RECESS = "#EFEAE0"  # box of the queue and of the waveform
LINE = "#DAD2BD"  # borders, separators
INK = "#201E19"  # text, trim markers
MUTED = "#6E6852"  # headings, secondary text
ACCENT = "#F2540C"  # active selection, main button, trim times, hints
ACCENT_SOFT = "#FBDFCB"  # selected queue row, switch on
BAR_ON = "#F26A2B"  # waveform inside the trim
BAR_OFF = "#C7C1B5"  # waveform outside the trim
OK = "#2E5C43"  # status ready and done, "found automatically"
ERROR = "#B3261E"  # status error
CAPTION = "#F5F1E6"  # title bar

DISABLED_OPACITY = 0.4


def color(value: str, alpha: float = 1.0) -> QColor:
    result = QColor(value)
    result.setAlphaF(alpha)
    return result


# --- Window and spacing (logical pixels) -------------------------------------

MIN_WIDTH = 1200
MIN_HEIGHT = 660
"""Minimum window size including the title bar."""
TITLE_BAR_HEIGHT = 32
"""Height of the native Windows 11 title bar at 100 %; the client area may be this
much lower than MIN_HEIGHT."""

HEADER_HEIGHT = 60
FOOTER_HEIGHT = 64
MARGIN = 28
"""Outer margin of the main area and gap between its two columns."""
QUEUE_WIDTH = 248
SECTION_HEAD_HEIGHT = 34
"""Row above the two boxes: queue heading on the left, file header on the right."""
SECTION_HEAD_GAP = 13
QUEUE_ROW_HEIGHT = 46
ADD_BUTTON_HEIGHT = 46
WAVEFORM_HEIGHT = 136
WAVEFORM_INSET = 16
"""Space left and right of the bars; time 0 and the end of the file sit there."""
BAR_WIDTH = 11
BAR_GAP = 3
BAR_TOP = 26  # the loudest bar ends here, below the handles of the markers
BAR_BOTTOM = 12  # distance of the bars' feet from the lower edge
BAR_MIN_HEIGHT = 2
MARKER_HANDLE_WIDTH = 10
MARKER_HANDLE_HEIGHT = 24
MARKER_HANDLE_TOP = 24  # below the strip of the position time
POSITION_LABEL_TOP = 4
POSITION_LABEL_HEIGHT = 16
"""Strip at the top of the waveform box in which the time of the playback line stands."""
POSITION_LABEL_INSET = 8  # keeps that time clear of the rounded corners
POSITION_LABEL_CLEARANCE = 6
"""Least distance of that time from the handles of the trim markers."""
TAB_CONTENT_HEIGHT = 186
"""Fixed, so nothing jumps when switching tabs."""

RADIUS_BOX = 14
RADIUS_SMALL = 12
RADIUS_COVER = 10
RADIUS_MENU = 10
MENU_TEXT_WIDTH = 320
"""Width at which a longer text inside a menu (an error message) wraps."""
QUIET_PILL_HEIGHT = 32

PILL_HEIGHT = 36
SMALL_PILL_HEIGHT = 26
MAIN_BUTTON_HEIGHT = 44
ROUND_BUTTON = 54  # quality buttons
INFO_BUTTON = 30  # the settings and the info button in the header
HEADER_BUTTON_GAP = 8
PLAY_BUTTON = 32
SWITCH_WIDTH = 44
SWITCH_HEIGHT = 24
DIAL_SIZE = 68
TEMPO_READOUT_WIDTH = 152
"""Fixed, so the dial does not move while the value changes."""
COVER_SIZE = 112

# --- Fonts -------------------------------------------------------------------

FONT_DIR = Path(__file__).resolve().parent / "fonts"
MONO = "IBM Plex Mono"
SANS = "IBM Plex Sans"
_FONT_FILES = (
    "IBMPlexMono-Regular.ttf",
    "IBMPlexMono-SemiBold.ttf",
    "IBMPlexMono-Bold.ttf",
    "IBMPlexSans-Regular.ttf",
    "IBMPlexSans-SemiBold.ttf",
    "IBMPlexSans-Bold.ttf",
)

# Qt sizes fonts in points; at the logical 96 dpi Qt uses on Windows one pixel is 0.75 pt.
_POINTS_PER_PIXEL = 0.75
_CAPS_SPACING = 112  # letter spacing of 0.12 em in per cent


class Text(Enum):
    """Text styles as (family, size in px, weight, caps letter spacing)."""

    WORDMARK = (MONO, 24, QFont.Weight.Bold, False)
    MODEL = (MONO, 13, QFont.Weight.Normal, True)
    HEADING = (MONO, 10.5, QFont.Weight.Normal, True)  # caps headings, pills, footer note
    TAB = (MONO, 11, QFont.Weight.Normal, True)
    TAB_ACTIVE = (MONO, 11, QFont.Weight.Bold, True)
    PILL = (MONO, 13, QFont.Weight.Normal, False)
    PILL_ACTIVE = (MONO, 13, QFont.Weight.DemiBold, False)
    COUNT = (MONO, 11.5, QFont.Weight.Bold, False)
    TIME = (MONO, 11.5, QFont.Weight.Normal, False)
    TIME_ACTIVE = (MONO, 11.5, QFont.Weight.Bold, False)  # trim points in the timeline
    ROW_NUMBER = (MONO, 11, QFont.Weight.Normal, False)
    VALUE = (MONO, 24, QFont.Weight.Bold, False)
    INFO = (MONO, 13, QFont.Weight.Bold, False)
    FILE_NAME = (SANS, 17, QFont.Weight.DemiBold, False)
    BODY = (SANS, 14, QFont.Weight.Normal, False)
    SMALL = (SANS, 12, QFont.Weight.Normal, False)
    ACTION = (MONO, 12, QFont.Weight.Bold, False)
    STATUS = (SANS, 12.5, QFont.Weight.Normal, False)
    ROW = (SANS, 14, QFont.Weight.Normal, False)
    MAIN_BUTTON = (SANS, 14, QFont.Weight.Bold, False)


def font(style: Text) -> QFont:
    family, pixels, weight, caps = style.value
    result = QFont(family)
    result.setPointSizeF(pixels * _POINTS_PER_PIXEL)
    result.setWeight(weight)
    if caps:
        result.setLetterSpacing(QFont.SpacingType.PercentageSpacing, _CAPS_SPACING)
    return result


def load_fonts() -> list[str]:
    """Register the bundled IBM Plex fonts; needs a QGuiApplication. Returns the
    family names that were loaded."""
    families: list[str] = []
    for name in _FONT_FILES:
        font_id = QFontDatabase.addApplicationFont(str(FONT_DIR / name))
        if font_id < 0:
            logger.warning("Font %s could not be loaded", name)
            continue
        families += QFontDatabase.applicationFontFamilies(font_id)
    return sorted(set(families))


# --- Style sheet for standard widgets ----------------------------------------

# Text colours of labels, selected with the dynamic property "tone" (widgets.set_tone).
TONES = {
    "ink": INK,
    "muted": MUTED,
    "faint": BAR_OFF,
    "accent": ACCENT,
    "ok": OK,
    "error": ERROR,
}

_TONE_RULES = "\n".join(
    f'QLabel[tone="{name}"] {{ color: {value}; }}' for name, value in TONES.items()
)

STYLESHEET = f"""
QWidget {{ color: {INK}; }}
#window, #exportTab, #metadataTab {{ background: {SURFACE}; }}
#infoPopup {{
    background: {SURFACE};
    border: 1px solid {LINE};
    border-radius: {RADIUS_SMALL}px;
}}
{_TONE_RULES}
QFrame[role="separator"] {{ background: {LINE}; border: none; }}
QLineEdit {{
    background: transparent;
    border: none;
    border-bottom: 1px solid {LINE};
    padding: 5px 2px 7px 2px;
    selection-background-color: {ACCENT_SOFT};
    selection-color: {INK};
}}
QLineEdit:focus {{ border-bottom: 1px solid {ACCENT}; }}
QLineEdit:disabled {{ color: {BAR_OFF}; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 6px 2px 6px 0; }}
QScrollBar::handle:vertical {{ background: {BAR_OFF}; border-radius: 3px; min-height: 24px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QMenu {{
    background: {SURFACE};
    border: 1px solid {LINE};
    border-radius: {RADIUS_MENU}px;
    padding: 6px;
}}
QMenu::item {{ padding: 7px 14px; border-radius: 6px; }}
QMenu::item:selected {{ background: {ACCENT_SOFT}; color: {INK}; }}
QMenu::item:disabled {{ color: {BAR_OFF}; }}
QMenu::indicator {{ width: 0; }}
"""
