"""Find the translatable texts in the code and keep the catalogues in step with it.

    uv run python tests/i18n_catalog.py         # update every catalogue in src/tonspur/locale
    uv run python tests/i18n_catalog.py fr      # the same, and start one for French

Texts are found where the code marks them: ``_("…")``, ``N_("…")``,
``ngettext("…", "…", n)``, ``pgettext("context", "…")`` and ``Message("…", …)``
(tonspur.core.i18n), with string literals, never f-strings. ``_(CONSTANT)`` and
``Message(CONSTANT)`` translate a constant that is marked with ``N_`` where it is
defined. A new text gets an empty translation, a text that is gone is
removed, existing translations stay. Afterwards fill in every empty ``msgstr``; the
tests in tests/test_i18n.py fail as long as one is missing.
"""

import ast
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src" / "tonspur"
sys.path.insert(0, str(ROOT / "src"))

from tonspur.core import i18n  # noqa: E402

MARKERS = {
    "_": ("msgid",),
    "N_": ("msgid",),
    "ngettext": ("msgid", "plural"),
    "pgettext": ("context", "msgid"),
    "Message": ("msgid",),
}
"""Name of the marking function and what its leading arguments are."""

DEFAULT_PLURAL_FORMS = "nplurals=2; plural=(n != 1);"
"""For a new catalogue; correct it for languages with other plural rules."""


@dataclass
class Message:
    msgid: str
    plural: str | None = None
    context: str | None = None
    files: list[str] = field(default_factory=list)

    @property
    def key(self) -> tuple[str | None, str]:
        return (self.context, self.msgid)


def marked_calls(tree: ast.AST) -> list[ast.Call]:
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in MARKERS
    ]
    return sorted(calls, key=lambda call: (call.lineno, call.col_offset))


def extract(source: Path = SOURCE) -> tuple[list[Message], list[str]]:
    """Every marked text of the code in the order of its first use, and the problems
    found (a marked call without string literals, a text with two plurals)."""
    messages: dict[tuple[str | None, str], Message] = {}
    problems: list[str] = []
    for path in sorted(source.rglob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        for call in marked_calls(ast.parse(path.read_text(encoding="utf-8"))):
            name = call.func.id  # type: ignore[attr-defined]
            roles = MARKERS[name]
            values = call.args[: len(roles)]
            constant = values and not isinstance(values[0], ast.Constant | ast.JoinedStr)
            if name in ("_", "Message") and constant:
                continue  # a constant marked with N_ where it is defined, or a variable
            if len(values) < len(roles) or not all(
                isinstance(value, ast.Constant) and isinstance(value.value, str) for value in values
            ):
                problems.append(f"{relative}:{call.lineno}: {name}() needs string literals")
                continue
            found = dict(zip(roles, (value.value for value in values), strict=True))  # type: ignore[attr-defined]
            message = Message(found["msgid"], found.get("plural"), found.get("context"))
            known = messages.setdefault(message.key, message)
            if known.plural != message.plural:
                problems.append(f"{relative}:{call.lineno}: {message.msgid!r} with two plurals")
            if relative not in known.files:
                known.files.append(relative)
    return list(messages.values()), problems


def _quote(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return '"' + escaped.replace("\t", "\\t") + '"'


def _header(language: str, old: i18n.Entry | None) -> str:
    if old is not None and old.translations[0]:
        return old.translations[0]
    return (
        "Project-Id-Version: Tonspur\n"
        f"Language: {language}\n"
        "MIME-Version: 1.0\n"
        "Content-Type: text/plain; charset=UTF-8\n"
        "Content-Transfer-Encoding: 8bit\n"
        f"Plural-Forms: {DEFAULT_PLURAL_FORMS}\n"
    )


def catalogue_text(language: str, messages: list[Message], old: list[i18n.Entry]) -> str:
    """The catalogue for ``language`` with exactly ``messages``, keeping the old
    translations."""
    known = {(entry.context, entry.msgid): entry for entry in old}
    header = _header(language, known.get((None, "")))
    lines = [
        f"# Tonspur: translation into the language {language!r}.",
        "# Source language: German (the texts in the code). Kept in step with the code by",
        "# tests/i18n_catalog.py; fill in every empty msgstr.",
        'msgid ""',
        'msgstr ""',
        *(_quote(line + "\n") for line in header.splitlines()),
    ]
    for message in messages:
        entry = known.get(message.key)
        lines.append("")
        lines.append("#: " + " ".join(message.files))
        if entry is not None and entry.fuzzy:
            lines.append("#, fuzzy")
        if message.context is not None:
            lines.append(f"msgctxt {_quote(message.context)}")
        lines.append(f"msgid {_quote(message.msgid)}")
        if message.plural is None:
            text = entry.translations[0] if entry is not None and entry.plural is None else ""
            lines.append(f"msgstr {_quote(text)}")
        else:
            lines.append(f"msgid_plural {_quote(message.plural)}")
            forms = entry.translations if entry is not None and entry.plural else ("", "")
            lines += [f"msgstr[{index}] {_quote(text)}" for index, text in enumerate(forms)]
    return "\n".join(lines) + "\n"


_WORD = re.compile(r"[^\W\d_]+")


def words(text: str) -> set[str]:
    return {word.casefold() for word in _WORD.findall(text)}


def _language_names() -> set[str]:
    """The words of the names of the languages, which every language shows in their own
    language ("DEUTSCH", "ENGLISH")."""
    return {word for code in i18n.available_languages() for word in words(i18n.native_name(code))}


def _catalogue_words(language: str) -> tuple[set[str], set[str]]:
    """The words of the German texts and those of their translations into ``language``."""
    german: set[str] = set()
    translated: set[str] = set()
    for entry in i18n.read_catalogue(language):
        if entry.msgid:
            german |= words(entry.msgid) | words(entry.plural or "")
            for text in entry.translations:
                translated |= words(text)
    return german, translated


def german_only_words(language: str = "en", shortest: int = 4) -> frozenset[str]:
    """Words of the German texts that no translation into ``language`` uses: if one of
    them shows up in that language, a text was left untranslated. Placeholders, words
    both languages share (Tempo, Cover, Album …) and the names of the languages are not
    among them."""
    german, translated = _catalogue_words(language)
    only = german - translated - _language_names()
    return frozenset(word for word in only if len(word) >= shortest)


def translation_only_words(shortest: int = 4) -> frozenset[str]:
    """Words of the translations that no German text uses: if one of them shows up in
    German, a text was left behind in another language."""
    german: set[str] = set()
    translated: set[str] = set()
    for language in i18n.available_languages():
        if language != i18n.SOURCE_LANGUAGE:
            source, target = _catalogue_words(language)
            german |= source
            translated |= target
    only = translated - german - _language_names()
    return frozenset(word for word in only if len(word) >= shortest)


def untranslated(texts: list[str], language: str = "en") -> list[str]:
    """The ``texts`` that are not in ``language``: in a translation those with a German
    word it never uses, in German those with a word only the translations use."""
    if language == i18n.SOURCE_LANGUAGE:
        foreign = translation_only_words()
    else:
        foreign = german_only_words(language)
    return [text for text in texts if words(text) & foreign]


def update(languages: list[str]) -> int:
    messages, problems = extract()
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        return 1
    found = [
        language for language in i18n.available_languages() if language != i18n.SOURCE_LANGUAGE
    ]
    for language in sorted(set(found) | set(languages)):
        path = i18n.catalogue_path(language)
        old = i18n.read_catalogue(language) if path.exists() else []
        path.write_text(catalogue_text(language, messages, old), encoding="utf-8", newline="\n")
        missing = sum(not entry.translated for entry in i18n.read_catalogue(language))
        print(f"{path.relative_to(ROOT)}: {len(messages)} texts, {missing} without translation")
    return 0


if __name__ == "__main__":
    raise SystemExit(update(sys.argv[1:]))
