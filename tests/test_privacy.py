"""Privacy: which connections Tonspur can open at all, and none without the online search."""

import ast
import re
import socket
import subprocess
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx
import pytest

from network_guard import NetworkGuard
from tonspur import cli
from tonspur.core import ffmpeg, lookup
from tonspur.core.convert import convert
from tonspur.core.errors import FfmpegError, LookupUnavailableError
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
    assert lookup.ALLOWED_HOSTS == ALLOWED_HOSTS
    assert lookup.COVER_IMAGE_DOMAIN == "archive.org", "where the Cover Art Archive redirects"
    assert all(url.startswith("https://") for url in urls)


def test_every_request_is_checked_against_the_allowed_hosts() -> None:
    allowed = [
        "https://musicbrainz.org/ws/2/recording",
        "https://api.acoustid.org/v2/lookup",
        "https://coverartarchive.org/release/x/front-500",
        "https://archive.org/download/mbid-x/mbid-x-1_thumb500.jpg",
        "https://ia800300.us.archive.org/1/items/mbid-x/mbid-x-1_thumb500.jpg",
    ]
    refused = [
        "http://musicbrainz.org/ws/2/recording",  # never without TLS
        "https://example.org/",
        "https://musicbrainz.org.example.org/",
        "https://notarchive.org/",
        "https://github.com/Konstantin-debug-2214/TONSPUR",
    ]
    assert all(lookup.host_allowed(httpx.URL(url)) for url in allowed)
    assert not any(lookup.host_allowed(httpx.URL(url)) for url in refused)


@pytest.mark.parametrize(
    "target",
    [
        "https://tracker.example.org/c.png",  # a host that is not allowed
        "http://archive.org/download/c.png",  # an allowed host, but without TLS
        "http://coverartarchive.org/release/x/front-500",  # back to the archive, no TLS
    ],
)
def test_a_redirect_elsewhere_is_never_followed(target: str) -> None:
    """Should the Cover Art Archive point somewhere else, or from https to http,
    Tonspur does not go there: the allow list is checked for every redirect."""
    sent: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(str(request.url))
        return httpx.Response(307, headers={"Location": target})

    service = lookup.LookupService(transport=httpx.MockTransport(handle))
    match = lookup.Match(
        artist="A",
        title="Lied",
        album=None,
        year=None,
        recording_id="11111111-1111-4111-8111-111111111111",
        score=100,
        source=lookup.MatchSource.TEXT,
        release_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    )

    with pytest.raises(LookupUnavailableError):
        service.fetch_cover(match)
    assert sent == [f"{lookup.COVER_ART_URL}/release/{match.release_id}/front-500"]


SECRET_KEY = "geheimer-schluessel-4711"


def redirecting_service(target: str, hosts: list[str], bodies: list[bytes]) -> lookup.LookupService:
    """Every first request is redirected to ``target`` (307, keeps method and body);
    whatever follows is answered with an empty JSON object."""

    def handle(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        bodies.append(request.read())
        if len(hosts) == 1:
            return httpx.Response(307, headers={"Location": target})
        return httpx.Response(200, json={})

    return lookup.LookupService(transport=httpx.MockTransport(handle), sleep=lambda _: None)


@pytest.mark.parametrize(
    "target",
    [
        "https://musicbrainz.org/ws/2/recording",  # another allowed host
        "https://api.acoustid.org/v2/lookup2",  # even the same host
    ],
)
def test_acoustid_follows_no_redirect_and_the_key_stays_put(target: str) -> None:
    hosts: list[str] = []
    bodies: list[bytes] = []
    service = redirecting_service(target, hosts, bodies)

    with pytest.raises(LookupUnavailableError):
        service._request(
            lookup.ACOUSTID,
            "POST",
            lookup.ACOUSTID_URL,
            None,
            data={"client": SECRET_KEY, "fingerprint": "AQAA", "duration": "12"},
        )

    assert hosts == ["api.acoustid.org"], "the redirect was not followed"
    assert SECRET_KEY.encode() in bodies[0], "the key went to AcoustID only"


@pytest.mark.parametrize(
    "target",
    [
        "https://archive.org/download/x.json",  # allowed for covers, not for MusicBrainz
        "https://coverartarchive.org/release/x",  # the same
        "http://musicbrainz.org/ws/2/recording",  # its own host, but without TLS
    ],
)
def test_musicbrainz_redirects_only_to_itself(target: str) -> None:
    hosts: list[str] = []
    service = redirecting_service(target, hosts, [])

    with pytest.raises(LookupUnavailableError):
        service._request(lookup.MUSICBRAINZ, "GET", lookup.MUSICBRAINZ_URL, None)

    assert hosts == ["musicbrainz.org"]


def test_musicbrainz_redirect_within_musicbrainz_is_followed() -> None:
    """The control for the test above."""
    hosts: list[str] = []
    service = redirecting_service("https://musicbrainz.org/ws/2/recording/", hosts, [])

    response = service._request(lookup.MUSICBRAINZ, "GET", lookup.MUSICBRAINZ_URL, None)

    assert response is not None and hosts == ["musicbrainz.org", "musicbrainz.org"]


def test_cover_redirects_to_the_internet_archive_still_work() -> None:
    """Cover Art Archive → archive.org → a storage host, as the real archive does."""
    hosts: list[str] = []
    image = b"\x89PNG\r\n\x1a\n" + b"cover" * 400

    def handle(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "coverartarchive.org":
            return httpx.Response(307, headers={"Location": "https://archive.org/download/c"})
        if request.url.host == "archive.org":
            target = "https://ia800300.us.archive.org/1/items/c.png"
            return httpx.Response(302, headers={"Location": target})
        return httpx.Response(200, content=image)

    service = lookup.LookupService(transport=httpx.MockTransport(handle), sleep=lambda _: None)
    match = lookup.Match(
        artist="A",
        title="Lied",
        album=None,
        year=None,
        recording_id="11111111-1111-4111-8111-111111111111",
        score=100,
        source=lookup.MatchSource.TEXT,
        release_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    )

    cover = service.fetch_cover(match)

    assert cover is not None and cover.data == image
    assert hosts == ["coverartarchive.org", "archive.org", "ia800300.us.archive.org"]


def test_a_change_of_host_never_carries_body_or_secrets() -> None:
    """The safety net behind the lists: whatever a redirect asks for (307 and 308 keep
    method and body), a request to another host goes without them."""
    previous = httpx.Request("POST", lookup.ACOUSTID_URL, data={"client": SECRET_KEY})
    headers = {
        "Authorization": "Bearer x", "Cookie": "s=1", "Proxy-Authorization": "y",
        "User-Agent": lookup.user_agent(), "Content-Type": "application/x-www-form-urlencoded",
    }  # fmt: skip
    elsewhere = httpx.Request(
        "POST", "https://archive.org/x", headers=headers, data={"client": SECRET_KEY}
    )
    same_host = httpx.Request("POST", "https://api.acoustid.org/v2/other", data={"a": "b"})

    sent = lookup._without_secrets(elsewhere, previous)

    assert sent.method == "GET" and sent.read() == b""
    assert {name.lower() for name in sent.headers} == {"user-agent", "host"}
    assert lookup._without_secrets(same_host, previous) is same_host


class LocalServer:
    """Counts the connections to a port on 127.0.0.1 and answers none of them."""

    def __init__(self) -> None:
        self.connections = 0
        self._socket = socket.create_server(("127.0.0.1", 0))
        self._socket.settimeout(0.2)
        self.url = f"http://127.0.0.1:{self._socket.getsockname()[1]}/lied.mp3"
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                connection, _ = self._socket.accept()
            except TimeoutError:
                continue
            self.connections += 1
            connection.close()

    def close(self) -> None:
        self._stop.set()
        self._thread.join()
        self._socket.close()


@pytest.fixture
def server() -> Iterator[LocalServer]:
    local = LocalServer()
    yield local
    local.close()


def test_every_ffmpeg_input_is_local_only() -> None:
    args = ["-i", "a.mp3", "-i", "pipe:0", "-map", "0", "out.mp3"]
    whitelist = list(ffmpeg.LOCAL_PROTOCOLS)
    assert ffmpeg._local_inputs(args) == [
        *whitelist, "-i", "a.mp3", *whitelist, "-i", "pipe:0", "-map", "0", "out.mp3"
    ]  # fmt: skip
    assert whitelist == ["-protocol_whitelist", "file,pipe"]


@pytest.mark.ffmpeg
def test_ffmpeg_and_ffprobe_never_open_a_url(server: LocalServer) -> None:
    """ffmpeg reads by content: a file that is really a playlist could point it to the
    network. Every input is limited to files and pipes, so nothing leaves the computer."""
    with pytest.raises(FfmpegError):
        ffmpeg.run_ffmpeg(["-i", server.url, "-f", "null", "-"])
    with pytest.raises(FfmpegError):
        ffmpeg.run_ffprobe(["-show_format", server.url], timeout=10)
    with pytest.raises(FfmpegError):
        ffmpeg.pipe_ffmpeg(["-i", server.url, "-f", "s16le", "pipe:1"], on_data=lambda _: None)
    assert server.connections == 0

    # The control: without the whitelist, ffmpeg does connect.
    plain = [str(ffmpeg.find_binary("ffprobe")), "-v", "quiet", "-rw_timeout", "2000000"]
    subprocess.run([*plain, server.url], capture_output=True, timeout=30, check=False)
    assert server.connections >= 1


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
