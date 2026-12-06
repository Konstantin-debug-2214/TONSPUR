"""Remembers the export settings, the online search switch and the language of the
interface between runs (QSettings; on Windows the registry under
HKEY_CURRENT_USER\\Software\\Tonspur\\Tonspur)."""

import logging
from pathlib import Path

from PySide6.QtCore import QSettings

from tonspur.core import i18n
from tonspur.core.convert import TEMPO_MAX, TEMPO_MIN
from tonspur.core.formats import QUALITY_LEVELS, AudioFormat
from tonspur.gui.session import ExportOptions

logger = logging.getLogger(__name__)

ORGANIZATION = "Tonspur"
APPLICATION = "Tonspur"

_FORMAT = "export/format"
_QUALITY = "export/quality"
_NORMALIZE = "export/normalize"
_TEMPO = "export/tempo"
_REMOVE_VOCALS = "export/remove_vocals"
_OUT_DIR = "export/out_dir"
_ONLINE_SEARCH = "online/search"
_LANGUAGE = "ui/language"
SYSTEM_LANGUAGE = "system"
"""Stored for "the language of Windows", the default."""


def user_settings() -> QSettings:
    """The settings of the current user."""
    return QSettings(ORGANIZATION, APPLICATION)


def load_options(settings: QSettings) -> ExportOptions:
    """The export settings chosen last. Whatever is missing or unusable falls back to
    the default, so the very first start gives MP3 at 320 kbit/s."""
    default = ExportOptions()
    try:
        fmt = AudioFormat(str(settings.value(_FORMAT, default.format.value)))
    except ValueError:
        fmt = default.format
    try:
        quality = int(str(settings.value(_QUALITY, default.quality)))
    except ValueError:
        quality = default.quality
    if quality not in QUALITY_LEVELS:
        quality = default.quality
    try:
        tempo = round(float(str(settings.value(_TEMPO, default.tempo))), 2)
    except ValueError:
        tempo = default.tempo
    if not TEMPO_MIN <= tempo <= TEMPO_MAX:  # also false for NaN
        tempo = default.tempo
    # The registry and INI files hand booleans back as text.
    normalize = _stored_bool(settings, _NORMALIZE, default.normalize)
    remove_vocals = _stored_bool(settings, _REMOVE_VOCALS, default.remove_vocals)
    return ExportOptions(
        format=fmt, quality=quality, normalize=normalize, tempo=tempo, remove_vocals=remove_vocals
    )


def _stored_bool(settings: QSettings, key: str, default: bool) -> bool:
    return str(settings.value(key, default)).lower() in ("true", "1")


def save_options(settings: QSettings, options: ExportOptions) -> None:
    settings.setValue(_FORMAT, options.format.value)
    settings.setValue(_QUALITY, options.quality)
    settings.setValue(_NORMALIZE, options.normalize)
    settings.setValue(_TEMPO, options.tempo)
    settings.setValue(_REMOVE_VOCALS, options.remove_vocals)


def load_out_dir(settings: QSettings) -> Path | None:
    """The target folder chosen last; None = next to each source file. A folder that
    is gone (a removed drive, a deleted folder) counts as not chosen."""
    stored = str(settings.value(_OUT_DIR, "") or "")
    if not stored:
        return None
    folder = Path(stored)
    try:
        return folder if folder.is_dir() else None
    except OSError:
        return None


def save_out_dir(settings: QSettings, out_dir: Path | None) -> None:
    settings.setValue(_OUT_DIR, str(out_dir) if out_dir is not None else "")


def load_online_search(settings: QSettings) -> bool:
    """Whether the online search is on; off until the user switches it on
    (privacy by default, also on the first start with empty settings)."""
    return _stored_bool(settings, _ONLINE_SEARCH, False)


def save_online_search(settings: QSettings, on: bool) -> None:
    settings.setValue(_ONLINE_SEARCH, on)


def load_language(settings: QSettings) -> str | None:
    """The language chosen for the interface, None for the language of Windows (the
    default, also for anything unusable)."""
    stored = str(settings.value(_LANGUAGE, SYSTEM_LANGUAGE) or SYSTEM_LANGUAGE)
    return stored if stored in i18n.available_languages() else None


def save_language(settings: QSettings, language: str | None) -> None:
    """Remember ``language`` for the interface; None = the language of Windows."""
    settings.setValue(_LANGUAGE, language if language is not None else SYSTEM_LANGUAGE)
