"""Translations: every text has one, nothing in the code bypasses them, and the language
is chosen as documented (tonspur.core.i18n)."""

import ast
import gc
import gettext
import io
import string
from pathlib import Path

import pytest

import i18n_catalog
from i18n_catalog import ROOT, SOURCE, extract, german_only_words, untranslated, words
from tonspur.core import i18n
from tonspur.core.convert import clip_stem, vocal_removal_notice
from tonspur.core.errors import CancelledError, ConversionError
from tonspur.core.i18n import Message, Number, _, decimal, ngettext
from tonspur.core.jobs import QueuePhase, QueueStatus

TRANSLATIONS = [language for language in i18n.available_languages() if language != "de"]


def catalogue(language: str) -> dict[tuple[str | None, str], i18n.Entry]:
    return {(entry.context, entry.msgid): entry for entry in i18n.read_catalogue(language)}


# --- The catalogues ------------------------------------------------------------------


def test_there_is_an_english_catalogue() -> None:
    assert i18n.available_languages() == ("de", "en")


def test_every_marked_text_is_found() -> None:
    messages, problems = extract()

    assert problems == []
    assert len(messages) > 150
    keys = {message.key for message in messages}
    assert (None, "WARTESCHLANGE") in keys
    assert ("decimal separator", ",") in keys


@pytest.mark.parametrize("language", TRANSLATIONS)
def test_every_text_has_a_translation(language: str) -> None:
    """The definition of done: no text of the code without a translation."""
    messages, _problems = extract()
    known = catalogue(language)

    missing = [message.msgid for message in messages if message.key not in known]
    empty = [
        message.msgid
        for message in messages
        if message.key in known and not known[message.key].translated
    ]
    hint = "run: uv run python tests/i18n_catalog.py, then fill in every empty msgstr"
    assert missing == [], hint
    assert empty == [], hint


@pytest.mark.parametrize("language", TRANSLATIONS)
def test_catalogue_holds_only_texts_of_the_code(language: str) -> None:
    messages, _problems = extract()
    used = {message.key for message in messages} | {(None, "")}

    assert [key for key in catalogue(language) if key not in used] == []


def _fields(text: str) -> set[str]:
    return {name for _text, name, _spec, _conv in string.Formatter().parse(text) if name}


@pytest.mark.parametrize("language", TRANSLATIONS)
def test_translations_keep_the_placeholders(language: str) -> None:
    wrong = []
    for entry in i18n.read_catalogue(language):
        if not entry.msgid:
            continue
        source = _fields(entry.msgid) | _fields(entry.plural or "")
        found = [_fields(text) for text in entry.translations]
        if entry.plural is None:
            ok = found[0] == source
        else:  # a form may leave out the count, as the German singular does
            ok = all(fields <= source for fields in found) and source <= set().union(*found)
        if not ok:
            wrong.append(entry.msgid)
    assert wrong == []


@pytest.mark.parametrize("language", TRANSLATIONS)
def test_catalogue_is_written_as_the_tool_writes_it(language: str) -> None:
    """The catalogue is what tests/i18n_catalog.py makes of it: sorted like the code,
    nothing hand-made that the next update would throw away."""
    import i18n_catalog

    messages, _problems = extract()
    path = i18n.catalogue_path(language)
    expected = i18n_catalog.catalogue_text(language, messages, i18n.read_catalogue(language))

    assert path.read_text(encoding="utf-8") == expected


def _docstrings_and_marked(tree: ast.AST) -> set[int]:
    """Ids of the string constants that are no text for the user, or already marked."""
    skipped: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            skipped.add(id(node.value))  # a docstring
        elif isinstance(node, ast.Call):
            func = node.func
            marked = isinstance(func, ast.Name) and func.id in i18n_catalog.MARKERS
            logged = (
                isinstance(func, ast.Attribute)
                and isinstance(func.value, ast.Name)
                and func.value.id == "logger"
            )
            if marked or logged:
                constants = [child for child in ast.walk(node) if isinstance(child, ast.Constant)]
                skipped |= {id(child) for child in constants}
    return skipped


ALLOWED_LITERALS = {
    # ISO 639-2 "undetermined", the language of lyrics in an ID3 USLT frame; not shown.
    ("src/tonspur/core/metadata.py", "und"),
}
"""(file, literal) that look German but are no text for the user."""


def german_literals(code: str, relative: str) -> list[str]:
    """The string literals of ``code`` that look German and are not marked for
    translation: with an umlaut or a word of the German texts that no translation uses.
    Docstrings and log messages are left out."""
    german = german_only_words() | {"und", "nicht", "oder", "keine", "wird", "für"}
    tree = ast.parse(code)
    skipped = _docstrings_and_marked(tree)
    found = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in skipped
        ):
            hits = words(node.value) & german
            umlaut = any(char in node.value for char in "äöüÄÖÜß")
            if (hits or umlaut) and (relative, node.value) not in ALLOWED_LITERALS:
                found.append(f"{relative}:{node.lineno}: {node.value!r}")
    return found


def test_no_german_text_bypasses_the_translations() -> None:
    """A text for the user that is not marked stays German in every language."""
    found = []
    for path in sorted(SOURCE.rglob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        found += german_literals(path.read_text(encoding="utf-8"), relative)
    assert found == []


def test_the_check_for_german_texts_is_not_blind() -> None:
    """The controls: an unmarked text is found, a marked one, a docstring and a log
    message are not."""
    code = (
        '"""Die Warteschlange."""\n'
        'label = Label("Datei wählen")\n'
        'title = f"{count} Dateien"\n'
        'marked = _("Datei wählen")\n'
        'logger.warning("Warteschlange voll")\n'
    )
    assert german_literals(code, "x.py") == ["x.py:2: 'Datei wählen'", "x.py:3: ' Dateien'"]
    assert {"warteschlange", "datei", "konvertieren", "ausschnitt"} <= german_only_words()
    assert not {"tempo", "cover", "album", "name", "tonspur"} & german_only_words()
    assert untranslated(["QUEUE", "Convert 2 files", "Warteschlange leer"]) == [
        "Warteschlange leer"
    ]


# --- Loading and plural forms ----------------------------------------------------------


def test_catalogue_round_trip_with_plural_and_context() -> None:
    text = (
        'msgid ""\nmsgstr ""\n"Language: en\\n"\n'
        '"Plural-Forms: nplurals=2; plural=(n != 1);\\n"\n\n'
        '#, fuzzy\nmsgid "Alt"\nmsgstr "Old"\n\n'
        'msgid "Zeile\\n\\"zwei\\""\nmsgstr ""\n"line\\n"\n"\\"two\\""\n\n'
        'msgctxt "decimal separator"\nmsgid ","\nmsgstr "."\n\n'
        'msgid "{count} Datei"\nmsgid_plural "{count} Dateien"\n'
        'msgstr[0] "{count} file"\nmsgstr[1] "{count} files"\n'
    )
    entries = i18n.parse_po(text)
    translations = gettext.GNUTranslations(io.BytesIO(i18n.mo_bytes(entries)))

    assert translations.gettext("Alt") == "Alt", "a fuzzy translation is not used"
    assert translations.gettext('Zeile\n"zwei"') == 'line\n"two"'
    assert translations.pgettext("decimal separator", ",") == "."
    assert translations.ngettext("{count} Datei", "{count} Dateien", 1) == "{count} file"
    assert translations.ngettext("{count} Datei", "{count} Dateien", 0) == "{count} files"
    assert translations.gettext("Unbekannt") == "Unbekannt"


def test_broken_catalogue_names_the_line() -> None:
    with pytest.raises(ValueError, match="x.po:2"):
        i18n.parse_po('msgid "a"\nmsgsrt "b"\n', "x.po")


def test_unknown_language_is_refused() -> None:
    with pytest.raises(ValueError, match="no catalogue"):
        i18n.set_language("xx")


def test_texts_follow_the_language() -> None:
    i18n.set_language("en")
    assert _("WARTESCHLANGE") == "QUEUE"
    assert ngettext("{count} FEHLER", "{count} FEHLER", 1).format(count=1) == "1 ERROR"
    assert ngettext("{count} FEHLER", "{count} FEHLER", 2).format(count=2) == "2 ERRORS"
    assert decimal(1.26, 2) == "1.26"
    assert decimal(-4.0, 1, sign=True) == "−4.0"
    assert str(CancelledError()) == "Cancelled."

    i18n.set_language("de")
    assert _("WARTESCHLANGE") == "WARTESCHLANGE"
    assert decimal(1.26, 2) == "1,26"
    assert decimal(4.0, 1, sign=True) == "+4,0"
    assert str(CancelledError()) == "Abgebrochen."


@pytest.mark.parametrize(
    ("language", "expected"),
    [("de", "Lied – Ausschnitt 00.10–00.31"), ("en", "Lied – Clip 00.10–00.31")],
)
def test_clip_file_names_follow_the_language(language: str, expected: str) -> None:
    i18n.set_language(language)

    assert clip_stem("Lied", 10.2, 31.9) == expected


def test_status_and_notices_in_english() -> None:
    i18n.set_language("en")
    converting = QueueStatus(QueuePhase.CONVERTING, 3, 1, 1, 0, 0.5)
    failed = QueueStatus(QueuePhase.ERROR, 3, 3, 0, 1, 1.0)

    assert converting.label == "CONVERTING 2 OF 3"
    assert failed.label == "1 ERROR"
    assert vocal_removal_notice("Lied.wav", 1) == (
        "Mono: vocals cannot be removed, Lied.wav converted without the effect."
    )


# --- Texts translated when they are shown --------------------------------------------------


def test_message_follows_the_language_it_is_shown_in() -> None:
    """Errors and notices are kept (in a job, an exception) and shown later, maybe after
    the language of the window changed: they are translated when shown."""
    notice = vocal_removal_notice("Lied.wav", 1)
    error = CancelledError()

    assert str(notice) == "Mono: Gesang entfernen nicht möglich, Lied.wav ohne Effekt konvertiert."
    assert str(error) == "Abgebrochen."
    i18n.set_language("en")
    assert str(notice) == "Mono: vocals cannot be removed, Lied.wav converted without the effect."
    assert str(error) == "Cancelled."
    assert f"{notice}" == str(notice)


def test_message_fields_follow_the_language_too() -> None:
    inner = Message("{name} enthält keine Tonspur.", name="Lied.wav")
    wrapped = Message("Unerwarteter Fehler bei {name}: {error}", name="x", error=CancelledError())
    number = Message(
        "Das Tempo muss zwischen {low}× und {high}× liegen.",
        low=Number(0.5, 2),
        high=Number(2.0, 2),
    )
    kept = Message.of(ConversionError(inner))

    i18n.set_language("en")

    assert str(kept) == str(inner) == "Lied.wav has no audio track."
    assert "Cancelled." in str(wrapped)
    assert "0.50×" in str(number) and "2.00×" in str(number)
    i18n.set_language("de")
    assert str(kept) == "Lied.wav enthält keine Tonspur."
    assert "0,50×" in str(number)


def test_message_keeps_no_exception() -> None:
    inner = Message("{name} enthält keine Tonspur.", name="Lied.wav")
    messages = [
        Message.of(ValueError("roh")),
        Message.of(ConversionError(inner)),
        Message(
            "Zielordner {folder} ist nicht beschreibbar: {error}", folder="x", error=OSError("voll")
        ),
        Message("Unerwarteter Fehler bei {name}: {error}", name="x", error=CancelledError()),
    ]

    for message in messages:
        assert not any(isinstance(item, BaseException) for item in gc.get_referents(message))
        assert not any(isinstance(field, BaseException) for field in message._fields.values())
    assert messages[0] == "roh"
    assert messages[1] is inner
    assert messages[2] == "Zielordner x ist nicht beschreibbar: voll"


def test_message_compares_like_its_text() -> None:
    message = Message("{name} enthält keine Tonspur.", name="Lied.wav")

    assert message == "Lied.wav enthält keine Tonspur."
    assert ("Lied.wav enthält keine Tonspur.",) == (message,)  # noqa: SIM300 (str first)
    assert "keine Tonspur" in message
    assert Message.of(message) is message
    assert Message.of(ValueError("roh")) == "roh"
    tail = message + " [mp3] Invalid data"
    assert str(tail) == "Lied.wav enthält keine Tonspur. [mp3] Invalid data"
    i18n.set_language("en")
    assert str(tail) == "Lied.wav has no audio track. [mp3] Invalid data"


def test_kept_errors_and_notices_are_messages() -> None:
    """Every text a job keeps is translated when shown, not when it was made."""
    from tonspur.core.jobs import JobSnapshot

    hints = JobSnapshot.__annotations__
    assert "Message" in str(hints["error"]) and "Message" in str(hints["notices"])
    assert isinstance(Message("x"), Message)


# --- Choosing the language ---------------------------------------------------------------


@pytest.fixture
def system(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    """Pretend the operating system runs in the language put into the list."""
    language: list[str | None] = [None]
    monkeypatch.setattr(i18n, "_windows_language", lambda: language[0])
    monkeypatch.setattr(i18n, "_posix_language", lambda: language[0])
    monkeypatch.delenv(i18n.LANG_ENV, raising=False)
    return language


@pytest.mark.parametrize(
    ("found", "expected"), [("de", "de"), ("en", "en"), ("fr", "en"), (None, "en")]
)
def test_system_language_is_german_or_else_english(
    system: list[str | None], found: str | None, expected: str
) -> None:
    system[0] = found

    assert i18n.system_language() == expected
    assert i18n.setup() == expected
    assert i18n.language() == expected


@pytest.mark.parametrize(("value", "expected"), [("en", "en"), ("DE", "de"), (" en ", "en")])
def test_environment_variable_overrides_the_system(
    system: list[str | None], monkeypatch: pytest.MonkeyPatch, value: str, expected: str
) -> None:
    system[0] = "de" if expected == "en" else "en"
    monkeypatch.setenv(i18n.LANG_ENV, value)

    assert i18n.setup() == expected


@pytest.mark.parametrize(
    ("environment", "preferred", "found", "expected"),
    [
        ("en", "de", "de", "en"),  # TONSPUR_LANG first
        (None, "en", "de", "en"),  # then the choice in the settings of the GUI
        (None, None, "de", "de"),  # then the language of Windows
        (None, "xx", "de", "de"),  # an unknown choice counts as none
        (None, None, "fr", "en"),  # Windows without a catalogue: English
    ],
)
def test_order_of_the_language_choice(
    system: list[str | None],
    monkeypatch: pytest.MonkeyPatch,
    environment: str | None,
    preferred: str | None,
    found: str,
    expected: str,
) -> None:
    system[0] = found
    if environment is not None:
        monkeypatch.setenv(i18n.LANG_ENV, environment)

    assert i18n.requested_language(preferred) == expected
    assert i18n.environment_language() == environment


def test_unknown_environment_value_falls_back_to_the_system(
    system: list[str | None], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    system[0] = "de"
    monkeypatch.setenv(i18n.LANG_ENV, "klingonisch")

    assert i18n.setup() == "de"
    assert "TONSPUR_LANG=klingonisch is not available" in caplog.text


def test_windows_language_is_read_from_windows() -> None:
    """On the machine itself: a two-letter code, as Windows reports its own language."""
    found = i18n._windows_language()

    assert found is None or (len(found) == 2 and found.isalpha())


def test_catalogues_are_package_data() -> None:
    """The catalogues sit inside the package, where PyInstaller's spec picks them up."""
    assert i18n.LOCALE_DIR == SOURCE / "locale"
    spec = (ROOT / "packaging" / "tonspur.spec").read_text(encoding="utf-8")
    assert '"locale"' in spec
    assert Path(i18n.catalogue_path("en")).is_file()
