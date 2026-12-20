"""The README: its links and pictures exist, and its command line examples are valid."""

import re
import shlex
from pathlib import Path

import pytest

from tonspur.cli import build_parser

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")

# Markdown links and images: [text](target) and ![alt](target)
LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)\)")


def local_targets() -> list[str]:
    targets = [target for target in LINK.findall(README) if "://" not in target]
    return [target.split("#")[0] for target in targets if not target.startswith("#")]


def examples() -> list[str]:
    blocks = re.findall(r"```powershell\n(.*?)```", README, flags=re.DOTALL)
    lines = [line.strip() for block in blocks for line in block.splitlines()]
    return [line for line in lines if line.startswith("tonspur ")]


def test_every_local_link_and_picture_exists() -> None:
    targets = local_targets()

    assert "docs/screenshots/en/export@1.5x.png" in targets
    assert "docs/projektbericht.md" in targets
    missing = [target for target in targets if not (ROOT / target).exists()]
    assert missing == []


def test_web_links_use_https_and_lead_to_the_releases() -> None:
    web = [target for target in LINK.findall(README) if "://" in target]
    assert web and all(target.startswith("https://") for target in web)
    releases = "https://github.com/Konstantin-debug-2214/TONSPUR/releases/latest"
    assert README.count(f"({releases})") == 2, "English and German download link"


@pytest.mark.parametrize("line", examples())
def test_command_line_example_is_valid(line: str) -> None:
    args = build_parser().parse_args(shlex.split(line, posix=True)[1:])

    assert args.command in ("convert", "lookup")


def test_examples_cover_both_commands() -> None:
    commands = {line.split()[1] for line in examples()}
    assert commands == {"convert", "lookup"}
