"""Translations of every text the user sees, with gettext from the standard library.

The texts in the code are German, the source language. Every other language is one
catalogue, ``tonspur/locale/<language>.po``; a new language needs nothing but that
file. The catalogues are read as they are (no compiled ``.mo`` files to keep in step):
they are turned into the ``.mo`` format in memory and handed to
``gettext.GNUTranslations``, which also evaluates their plural rule.

Mark texts with ``_`` (translated where they are used), ``ngettext`` (singular and
plural), ``pgettext`` (a short text that needs a context) or ``N_`` (only marked, for
constants: translate them with ``_`` where they are shown, never at import). Texts are
``str.format`` patterns with named fields, never f-strings, so that a translation can
move the fields: ``_("{name} enthält keine Tonspur.").format(name=path.name)``.

The language is chosen once per program run (``setup``): ``TONSPUR_LANG`` (``de`` or
``en``) if set, otherwise the language of Windows if there is a catalogue for it,
otherwise English.
"""

import ctypes
import gettext
import io
import locale
import logging
import os
import struct
import sys
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

LANG_ENV = "TONSPUR_LANG"
SOURCE_LANGUAGE = "de"
"""The language of the texts in the code."""
FALLBACK_LANGUAGE = "en"
"""For a system language without a catalogue."""
LOCALE_DIR = Path(__file__).resolve().parents[1] / "locale"

_CONTEXT_SEPARATOR = "\x04"
_MO_MAGIC = 0x950412DE


@dataclass(frozen=True)
class Entry:
    """One message of a catalogue."""

    msgid: str
    translations: tuple[str, ...]
    """One text, or one per plural form."""
    plural: str | None = None
    context: str | None = None
    fuzzy: bool = False

    @property
    def key(self) -> str:
        """The message as gettext looks it up."""
        return (
            self.msgid if self.context is None else self.context + _CONTEXT_SEPARATOR + self.msgid
        )

    @property
    def translated(self) -> bool:
        return not self.fuzzy and all(self.translations)


# --- Catalogues ---------------------------------------------------------------


def catalogue_path(language: str) -> Path:
    return LOCALE_DIR / f"{language}.po"


def available_languages() -> tuple[str, ...]:
    """The source language and every language with a catalogue, sorted."""
    found = {path.stem for path in LOCALE_DIR.glob("*.po")} if LOCALE_DIR.is_dir() else set()
    return tuple(sorted(found | {SOURCE_LANGUAGE}))


def _unquote(token: str, where: str) -> str:
    if len(token) < 2 or not token.startswith('"') or not token.endswith('"'):
        raise ValueError(f"{where}: expected a quoted string, got {token!r}")
    text, result, index = token[1:-1], [], 0
    escapes = {"n": "\n", "t": "\t", '"': '"', "\\": "\\"}
    while index < len(text):
        char = text[index]
        if char == "\\":
            following = text[index + 1 : index + 2]
            if following not in escapes:
                raise ValueError(f"{where}: unknown escape \\{following}")
            result.append(escapes[following])
            index += 2
        else:
            result.append(char)
            index += 1
    return "".join(result)


def parse_po(text: str, name: str = "catalogue") -> list[Entry]:
    """The entries of a ``.po`` file, the header (msgid "") included. Obsolete entries
    (``#~``) are left out."""
    entries: list[Entry] = []
    fields: dict[str, str] = {}
    fuzzy = False
    current: str | None = None

    def finish() -> None:
        nonlocal fields, fuzzy, current
        if "msgid" in fields:
            if "msgid_plural" in fields:
                forms = sorted(key for key in fields if key.startswith("msgstr["))
                translations = tuple(fields[key] for key in forms)
            else:
                translations = (fields.get("msgstr", ""),)
            entries.append(
                Entry(
                    msgid=fields["msgid"],
                    translations=translations,
                    plural=fields.get("msgid_plural"),
                    context=fields.get("msgctxt"),
                    fuzzy=fuzzy,
                )
            )
        elif fields:
            raise ValueError(f"{name}: an entry without msgid")
        fields, fuzzy, current = {}, False, None

    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        where = f"{name}:{number}"
        if not line:
            finish()
        elif line.startswith("#"):
            if "msgid" in fields:
                finish()
            if line.startswith("#,") and "fuzzy" in {flag.strip() for flag in line[2:].split(",")}:
                fuzzy = True
        elif line.startswith('"'):
            if current is None:
                raise ValueError(f"{where}: a string outside an entry")
            fields[current] += _unquote(line, where)
        else:
            keyword, _space, rest = line.partition(" ")
            if keyword in ("msgctxt", "msgid") and "msgid" in fields:
                finish()
            if keyword not in ("msgctxt", "msgid", "msgid_plural", "msgstr") and not (
                keyword.startswith("msgstr[") and keyword.endswith("]")
            ):
                raise ValueError(f"{where}: unknown keyword {keyword!r}")
            if keyword.startswith("msgstr["):
                keyword = f"msgstr[{int(keyword[7:-1]):03d}]"  # sorts 2 before 10
            current = keyword
            fields[keyword] = _unquote(rest.strip(), where)
    finish()
    return entries


def read_catalogue(language: str) -> list[Entry]:
    path = catalogue_path(language)
    return parse_po(path.read_text(encoding="utf-8"), path.name)


def mo_bytes(entries: list[Entry]) -> bytes:
    """The translated entries in the binary ``.mo`` format that gettext reads. Untranslated
    and fuzzy entries are left out, so gettext shows the source text for them."""
    messages: dict[bytes, bytes] = {}
    for entry in entries:
        if not entry.translated and entry.msgid:
            continue
        name = entry.key if entry.plural is None else entry.key + "\0" + entry.plural
        messages[name.encode("utf-8")] = "\0".join(entry.translations).encode("utf-8")
    keys = sorted(messages)
    header_size = 7 * 4
    table_size = 8 * len(keys)
    ids = b"".join(key + b"\0" for key in keys)
    strs = b"".join(messages[key] + b"\0" for key in keys)
    ids_start = header_size + 2 * table_size
    strs_start = ids_start + len(ids)
    id_table: list[int] = []
    str_table: list[int] = []
    id_offset = str_offset = 0
    for key in keys:
        value = messages[key]
        id_table += [len(key), ids_start + id_offset]
        str_table += [len(value), strs_start + str_offset]
        id_offset += len(key) + 1
        str_offset += len(value) + 1
    header = struct.pack(
        "<7I", _MO_MAGIC, 0, len(keys), header_size, header_size + table_size, 0, 0
    )
    tables = struct.pack(f"<{len(id_table)}I", *id_table)
    tables += struct.pack(f"<{len(str_table)}I", *str_table)
    return header + tables + ids + strs


def load_translations(language: str) -> gettext.NullTranslations:
    """The translations into ``language``; the source language translates nothing."""
    if language == SOURCE_LANGUAGE:
        return gettext.NullTranslations()
    if language not in available_languages():
        raise ValueError(f"no catalogue for language {language!r}")
    return gettext.GNUTranslations(io.BytesIO(mo_bytes(read_catalogue(language))))


# --- Choosing the language ------------------------------------------------------


def _windows_language() -> str | None:
    """The language of the Windows user interface, e.g. "de"."""
    try:
        language_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()
    except (AttributeError, OSError):
        return None
    name = locale.windows_locale.get(int(language_id))
    return name.split("_")[0].lower() if name else None


def _posix_language() -> str | None:
    for variable in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(variable)
        if value:
            return value.split("_")[0].split(".")[0].lower() or None
    name = locale.getlocale()[0]
    return name.split("_")[0].lower() if name else None


def system_language() -> str:
    """The language of the operating system if Tonspur has it, otherwise English."""
    found = _windows_language() if sys.platform == "win32" else _posix_language()
    return found if found in available_languages() else FALLBACK_LANGUAGE


def requested_language() -> str:
    """``TONSPUR_LANG`` if it names an available language, otherwise the system language."""
    wanted = os.environ.get(LANG_ENV, "").strip().lower()
    if wanted in available_languages():
        return wanted
    if wanted:
        logger.warning(
            "%s=%s is not available (%s); using the system language",
            LANG_ENV,
            wanted,
            ", ".join(available_languages()),
        )
    return system_language()


_language: str | None = None
_translations: gettext.NullTranslations = gettext.NullTranslations()


def set_language(language: str) -> None:
    """Show every text from now on in ``language``. Texts already shown stay as they are."""
    global _language, _translations
    _translations = load_translations(language)
    _language = language


def setup() -> str:
    """Choose the language for this program run (``requested_language``); returns it."""
    language = requested_language()
    set_language(language)
    return language


def language() -> str:
    """The language texts are shown in; chosen on first use if nobody has yet."""
    if _language is None:
        setup()
    assert _language is not None
    return _language


def _current() -> gettext.NullTranslations:
    if _language is None:
        setup()
    return _translations


# --- Marking texts ----------------------------------------------------------------


def _(message: str) -> str:
    """``message`` in the current language."""
    return _current().gettext(message)


def ngettext(singular: str, plural: str, count: int) -> str:
    """The singular or plural form for ``count``, in the current language. Both are
    patterns; ``count`` still has to be filled in with ``format``."""
    return _current().ngettext(singular, plural, count)


def pgettext(context: str, message: str) -> str:
    """``message`` in the current language, where ``context`` tells the translator what
    a short or ambiguous text means."""
    return _current().pgettext(context, message)


def N_(message: str) -> str:  # noqa: N802 (the gettext convention)
    """Mark ``message`` for translation without translating it (for constants)."""
    return message


def decimal(value: float, digits: int, *, sign: bool = False) -> str:
    """``value`` with ``digits`` decimals and the decimal separator of the current
    language; with ``sign`` always signed, with a real minus sign."""
    text = f"{value:+.{digits}f}" if sign else f"{value:.{digits}f}"
    separator = pgettext("decimal separator", ",")
    return text.replace(".", separator).replace("-", "−")
