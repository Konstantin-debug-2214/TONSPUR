"""Tonspur is published under GPL-3.0-or-later: the files that say so agree."""

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_license_file_is_the_gpl_3_text() -> None:
    text = (ROOT / "LICENSE").read_text(encoding="utf-8")

    assert "GNU GENERAL PUBLIC LICENSE" in text.splitlines()[0]
    assert "Version 3, 29 June 2007" in text
    assert "END OF TERMS AND CONDITIONS" in text
    # The installer ships the same text for ffmpeg; the two must not drift apart.
    shipped = (ROOT / "packaging" / "licenses" / "GPL-3.0.txt").read_text(encoding="utf-8")
    assert text == shipped


def test_project_metadata_names_the_license() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]

    assert project["license"] == "GPL-3.0-or-later"
    assert project["license-files"] == ["LICENSE"]
    assert any("GPLv3+" in classifier for classifier in project["classifiers"])


def test_installer_ships_the_license_of_tonspur() -> None:
    script = (ROOT / "packaging" / "tonspur.iss").read_text(encoding="utf-8")
    overview = (ROOT / "packaging" / "licenses" / "LIESMICH.txt").read_text(encoding="utf-8")

    (line,) = [line for line in script.splitlines() if "..\\LICENSE" in line]
    assert 'DestDir: "{app}\\licenses"' in line and "Tonspur-LICENSE.txt" in line
    assert "GPL-3.0-or-later" in overview and "Tonspur-LICENSE.txt" in overview
