"""The installer script (packaging/tonspur.iss): both languages, and nothing that touches
the settings of the user, so that an update keeps them."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = (ROOT / "packaging" / "tonspur.iss").read_text(encoding="utf-8")
LANGUAGES = ("english", "german")


def section(name: str) -> list[str]:
    """The lines of section [name], without comments and empty lines."""
    match = re.search(rf"^\[{name}\]\n(.*?)(?=^\[|\Z)", SCRIPT, flags=re.MULTILINE | re.DOTALL)
    assert match, f"no section [{name}]"
    lines = (line.strip() for line in match.group(1).splitlines())
    return [line for line in lines if line and not line.startswith(";")]


def setup_value(name: str) -> str:
    (value,) = [line.split("=", 1)[1] for line in section("Setup") if line.startswith(f"{name}=")]
    return value


def test_setup_speaks_english_and_german_by_the_language_of_windows() -> None:
    names = [re.match(r'Name: "(\w+)"', line).group(1) for line in section("Languages")]  # type: ignore[union-attr]

    # The first language is the one for every Windows without a match, as in the app.
    assert names == list(LANGUAGES)
    assert setup_value("ShowLanguageDialog") == "no"
    # Otherwise an update over 1.0.0 (German only) would always speak German.
    assert setup_value("UsePreviousLanguage") == "no"


def test_every_custom_message_exists_in_both_languages() -> None:
    defined: dict[str, set[str]] = {}
    for line in section("CustomMessages"):
        language, name = line.split("=", 1)[0].split(".")
        defined.setdefault(name, set()).add(language)
    used = set(re.findall(r"\{cm:(\w+)", SCRIPT))

    assert used and used <= defined.keys()
    assert all(languages == set(LANGUAGES) for languages in defined.values())


def test_no_text_for_the_user_bypasses_the_custom_messages() -> None:
    lines = section("Tasks") + section("Run")
    descriptions = [re.search(r'Description: "([^"]*)"', line) for line in lines]

    assert descriptions and all(found for found in descriptions)
    assert all(found.group(1).startswith("{cm:") for found in descriptions if found)


def test_an_update_keeps_the_settings_of_the_user() -> None:
    # Same AppId as 1.0.0: the update replaces the installation instead of adding one.
    # The second one is that of the test build (/DUpdateTest, packaging/update_test.py).
    real, test = [line for line in section("Setup") if line.startswith("AppId=")]
    assert real == "AppId={{3231F48A-7E1B-4B5B-B8FA-FCFC3142EF5B}"
    assert test != real
    lines = SCRIPT.splitlines()
    assert lines[lines.index(real) - 2] == "#ifndef UpdateTest"
    # The settings live in HKCU\Software\Tonspur (QSettings); nothing deletes them.
    for name in ("Registry", "UninstallDelete"):
        assert f"[{name}]" not in SCRIPT
    assert "RegDelete" not in SCRIPT


def test_an_update_leaves_nothing_of_the_old_bundle() -> None:
    # Otherwise tonspur-1.0.0.dist-info stays next to the new one, and the program
    # reports the old version at runtime.
    entries = section("InstallDelete")

    assert entries == [
        f'Type: filesandordirs; Name: "{{app}}\\{folder}"; Check: IsTonspurFolder'
        for folder in ("_internal", "licenses")
    ]
    # Only in a folder that really holds Tonspur, never in one chosen by hand for
    # something else.
    assert "function IsTonspurFolder: Boolean;" in SCRIPT
    assert "{app}\\_internal\\tonspur" in SCRIPT
