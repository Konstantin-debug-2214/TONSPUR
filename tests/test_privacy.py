"""Privacy: which connections Tonspur can open at all, and none without the online search."""

import ast
import re
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from network_guard import NetworkGuard
from tonspur import cli
from tonspur.core import lookup
from tonspur.core.convert import convert
from tonspur.core.formats import AudioFormat

SOURCE = Path(__file__).resolve().parents[1] / "src" / "tonspur"
ALLOWED_HOSTS = {"musicbrainz.org", "api.acoustid.org", "coverartarchive.org"}
NETWORK_MODULES = {
    "httpx", "httpcore", "requests", "urllib", "urllib3", "http", "socket", "ssl",
    "aiohttp", "websocket", "websockets", "ftplib", "smtplib", "xmlrpc",
    "PySide6.QtNetwork", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebSockets",
}  # fmt: skip


@pytest.fixture
def guard(monkeypatch: pytest.MonkeyPatch) -> Iterator[NetworkGuard]:
    """No connection can be opened; the real online service would be used."""
    monkeypatch.delenv(lookup.ACOUSTID_KEY_ENV, raising=False)
    monkeypatch.setattr(lookup, "_default_service", None)
    network = NetworkGuard()
    network.install(monkeypatch)
    yield network


def imports_of(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
            found |= {f"{node.module}.{alias.name}" for alias in node.names}
    return found


def test_only_the_lookup_module_uses_the_network() -> None:
    users: dict[str, set[str]] = {}
    for path in SOURCE.rglob("*.py"):
        names = imports_of(path)
        network = {
            name for name in names
            if any(name == module or name.startswith(module + ".") for module in NETWORK_MODULES)
        }  # fmt: skip
        if network:
            users[str(path.relative_to(SOURCE))] = network

    assert users == {str(Path("core") / "lookup.py"): {"httpx"}}


def test_the_only_hosts_are_musicbrainz_acoustid_and_the_cover_art_archive() -> None:
    hosts: set[str] = set()
    for path in SOURCE.rglob("*.py"):
        hosts |= set(re.findall(r"https?://([^/\s\"')]+)", path.read_text(encoding="utf-8")))

    # github.com only appears as the contact address in the User-Agent, as MusicBrainz asks.
    assert hosts == ALLOWED_HOSTS | {"github.com"}
    assert lookup.REPO_URL.startswith("https://github.com/")
    assert lookup.user_agent().endswith(f"( {lookup.REPO_URL} )")


def test_lookup_talks_to_the_named_services_only() -> None:
    urls = (lookup.MUSICBRAINZ_URL, lookup.ACOUSTID_URL, lookup.COVER_ART_URL)
    assert {re.sub(r"^https://([^/]+).*$", r"\1", url) for url in urls} == ALLOWED_HOSTS
    assert all(url.startswith("https://") for url in urls)


@pytest.mark.ffmpeg
def test_converting_opens_no_connection(
    guard: NetworkGuard, make_audio: Callable[..., Path], capsys: pytest.CaptureFixture[str]
) -> None:
    source = make_audio("Lied.wav", duration=1.0, tags={"artist": "A", "title": "Lied"})

    convert(source, AudioFormat.MP3, normalize=True, tempo=1.1)
    assert cli.main(["convert", str(source), "-f", "flac", "--start", "0.2"]) == 0

    assert guard.attempts == []
    capsys.readouterr()


@pytest.mark.ffmpeg
def test_lookup_reaches_musicbrainz_only_without_a_key(
    guard: NetworkGuard, make_audio: Callable[..., Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """The control: the guard sees the requests that --lookup makes."""
    source = make_audio("Lied.wav", duration=1.0, tags={"artist": "A", "title": "Lied"})

    cli.main(["convert", str(source), "-f", "mp3", "--lookup"])

    assert guard.hosts() == {"musicbrainz.org"}
    capsys.readouterr()
