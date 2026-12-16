"""Online search (lookup.py) with a mocked network; real requests only with -m online."""

import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from importlib.metadata import version
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from binaries import REQUIRE_BINARIES_ENV, binaries_required
from tonspur import cli
from tonspur.core import lookup
from tonspur.core.convert import convert
from tonspur.core.cover import JPEG, PNG, Cover, read_cover
from tonspur.core.errors import CancelledError, FfmpegNotFoundError, LookupUnavailableError
from tonspur.core.ffmpeg import find_binary
from tonspur.core.formats import AudioFormat
from tonspur.core.jobs import ExportSettings, JobQueue, JobState, QueuePhase
from tonspur.core.lookup import (
    AUTO_APPLY_SCORE,
    UNAVAILABLE_NOTICE,
    Fingerprint,
    LookupService,
    Match,
    MatchSource,
    RateLimiter,
    build_query,
)
from tonspur.core.metadata import Tags, read_tags

RECORDING = "11111111-1111-4111-8111-111111111111"
OTHER_RECORDING = "22222222-2222-4222-8222-222222222222"
ALBUM = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
ALBUM_GROUP = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
COMPILATION = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"

SECRET_KEY = "geheimer-schluessel-4711"
COVER_BYTES = b"\x89PNG\r\n\x1a\n" + b"cover" * 10

SOURCE_TAGS = Tags(artist="Die Ärzte", title="Schrei nach Liebe")
FOUND_TAGS = Tags(
    artist="Die Ärzte",
    title="Schrei nach Liebe",
    album="Die Bestie in Menschengestalt",
    year="1993",
)


def release(
    mbid: str = ALBUM,
    title: str = "Die Bestie in Menschengestalt",
    date: str = "1993-10-04",
    *,
    status: str = "Official",
    primary: str = "Album",
    secondary: tuple[str, ...] = (),
    group: str = ALBUM_GROUP,
) -> dict[str, Any]:
    return {
        "id": mbid,
        "title": title,
        "status": status,
        "date": date,
        "release-group": {"id": group, "primary-type": primary, "secondary-types": list(secondary)},
    }


def recording(
    mbid: str = RECORDING,
    title: str = "Schrei nach Liebe",
    artist: str = "Die Ärzte",
    *,
    score: int = 100,
    releases: tuple[dict[str, Any], ...] | None = None,
) -> dict[str, Any]:
    return {
        "id": mbid,
        "score": score,
        "title": title,
        "artist-credit": [{"name": artist, "artist": {"name": artist}}],
        "first-release-date": "1993-09-10",
        "releases": list(releases if releases is not None else (release(),)),
    }


class FakeNet:
    """Stands in for MusicBrainz, AcoustID and the Cover Art Archive."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.sleeps: list[float] = []
        self.now = 0.0
        self.recordings: list[dict[str, Any]] = []
        self.musicbrainz_failures: list[httpx.Response | type[httpx.HTTPError]] = []
        """Answers given before the regular one, one per request."""
        self.acoustid: dict[str, Any] | type[httpx.HTTPError] = {"status": "ok", "results": []}
        self.acoustid_status = 200
        self.covers: dict[str, bytes] = {}
        """Cover Art Archive path, e.g. /release/<id>/front-500, to image."""
        self.offline = False
        self.cover_archive_down = False

    def service(self) -> LookupService:
        return LookupService(
            transport=httpx.MockTransport(self.handle), clock=lambda: self.now, sleep=self._sleep
        )

    def _sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def sent_to(self, host: str) -> list[httpx.Request]:
        return [request for request in self.requests if request.url.host == host]

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.offline:
            raise httpx.ConnectError("getaddrinfo failed", request=request)
        match request.url.host:
            case "musicbrainz.org":
                if self.musicbrainz_failures:
                    failure = self.musicbrainz_failures.pop(0)
                    if isinstance(failure, httpx.Response):
                        return failure
                    raise failure("simulated", request=request)
                return httpx.Response(200, json={"count": 1, "recordings": self.recordings})
            case "api.acoustid.org":
                if not isinstance(self.acoustid, dict):
                    raise self.acoustid("simulated", request=request)
                return httpx.Response(self.acoustid_status, json=self.acoustid)
            case "coverartarchive.org":
                if self.cover_archive_down:
                    raise httpx.ReadTimeout("simulated", request=request)
                if request.url.path in self.covers:
                    target = f"https://archive.org/download{request.url.path}.png"
                    return httpx.Response(307, headers={"Location": target})
                return httpx.Response(404)
            case "archive.org":
                path = request.url.path.removeprefix("/download").removesuffix(".png")
                return httpx.Response(200, content=self.covers[path])
        raise AssertionError(f"unexpected request to {request.url}")


@pytest.fixture
def net(monkeypatch: pytest.MonkeyPatch) -> FakeNet:
    """A fake network behind the shared lookup service."""
    fake = FakeNet()
    monkeypatch.setattr(lookup, "_default_service", fake.service())
    return fake


@pytest.fixture
def fake_fingerprint(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Replaces fpcalc; the list collects the fingerprinted paths."""
    calls: list[Path] = []

    def fingerprint(path: Path) -> Fingerprint:
        calls.append(path)
        return Fingerprint(duration=187, fingerprint="AQAAfingerprint")

    monkeypatch.setattr(lookup, "fingerprint", fingerprint)
    return calls


def query_of(request: httpx.Request) -> str:
    return request.url.params["query"]


# --- Query -------------------------------------------------------------------


def test_query_uses_artist_and_title_tags() -> None:
    query = build_query(Tags(artist="AC/DC", title='T.N.T. "Live"'), "Track 01")

    assert query is not None
    assert query.lucene == r"recording:(t.n.t. \"live\") AND artist:(ac\/dc)"
    assert query.readings == (("AC/DC", 'T.N.T. "Live"'),)


def test_query_with_title_only() -> None:
    query = build_query(Tags(title="Yesterday", artist=" "), "x")

    assert query is not None
    assert query.lucene == "recording:(yesterday)"
    assert query.readings == ((None, "Yesterday"),)


@pytest.mark.parametrize(
    "stem",
    [
        "Die Ärzte - Schrei nach Liebe",
        "03 Die_Ärzte_-_Schrei_nach_Liebe",
        "07. Die Ärzte – Schrei nach Liebe (Official Video) [HD]",
    ],
)
def test_query_reads_file_name_as_artist_and_title_both_ways(stem: str) -> None:
    # An artist tag alone does not help: without a title the file name is used.
    query = build_query(Tags(artist="Unbekannt"), stem)

    assert query is not None
    assert query.readings == (
        ("Die Ärzte", "Schrei nach Liebe"),
        ("Schrei nach Liebe", "Die Ärzte"),
    )
    assert query.lucene == (
        "(recording:(schrei nach liebe) AND artist:(die ärzte)) OR "
        "(recording:(die ärzte) AND artist:(schrei nach liebe))"
    )


def test_query_from_file_name_without_separator() -> None:
    query = build_query(Tags(), "Queen Bohemian Rhapsody (Remastered 2011)")

    assert query is not None
    assert query.text == "Queen Bohemian Rhapsody (Remastered 2011)"
    assert query.lucene == (
        r"recording:(queen bohemian rhapsody \(remastered 2011\)) OR "
        r"artist:(queen bohemian rhapsody \(remastered 2011\))"
    )


@pytest.mark.parametrize("stem", ["", "___", "[HD]", "- -"])
def test_no_query_without_anything_to_search(stem: str) -> None:
    assert build_query(Tags(), stem) is None


# --- Text search: matches ----------------------------------------------------


def test_search_returns_matches_for_the_gui_to_choose_from(net: FakeNet) -> None:
    net.recordings = [
        recording(),
        recording(OTHER_RECORDING, "Schrei nach Liebe (Live)", releases=()),
        recording("33333333-3333-4333-8333-333333333333", "Etwas ganz anderes", "Niemand"),
    ]

    matches = net.service().search(Path("egal.mp3"), SOURCE_TAGS)

    assert matches[0] == Match(
        artist="Die Ärzte",
        title="Schrei nach Liebe",
        album="Die Bestie in Menschengestalt",
        year="1993",
        score=100,
        source=MatchSource.TEXT,
        recording_id=RECORDING,
        release_id=ALBUM,
        release_group_id=ALBUM_GROUP,
    )
    assert matches[0].tags == FOUND_TAGS
    # Without a release: no album, the year of the first release.
    assert (matches[1].album, matches[1].year, matches[1].release_id) == (None, "1993", None)
    assert [match.score for match in matches] == sorted(
        (match.score for match in matches), reverse=True
    )
    assert AUTO_APPLY_SCORE > matches[1].score > matches[2].score

    (request,) = net.requests
    assert request.url.host == "musicbrainz.org" and request.url.path == "/ws/2/recording"
    assert query_of(request) == "recording:(schrei nach liebe) AND artist:(die ärzte)"
    assert request.url.params["fmt"] == "json"


def test_user_agent_names_version_and_contact(net: FakeNet) -> None:
    net.service().search(Path("egal.mp3"), SOURCE_TAGS)

    agent = net.requests[0].headers["User-Agent"]
    assert agent == f"Tonspur/{version('tonspur')} ( {lookup.REPO_URL} )"
    assert lookup.REPO_URL.startswith("https://github.com/")


def test_album_prefers_the_official_studio_album(net: FakeNet) -> None:
    releases = (
        release(COMPILATION, "Bravo Hits 5", "1993-01-01", secondary=("Compilation",)),
        release("dddddddd-dddd-4ddd-8ddd-dddddddddddd", "Bootleg", "1990", status="Bootleg"),
        release(
            "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee", "Schrei nach Liebe", "1993", primary="Single"
        ),
        release(ALBUM, "Die Bestie in Menschengestalt", "1994-02-01"),
        release(
            "ffffffff-ffff-4fff-8fff-ffffffffffff", "Die Bestie in Menschengestalt", "1993-10-04"
        ),
    )
    net.recordings = [recording(releases=releases)]

    (match,) = net.service().search(Path("egal.mp3"), SOURCE_TAGS)

    assert (match.album, match.year) == ("Die Bestie in Menschengestalt", "1993")
    assert match.release_id == "ffffffff-ffff-4fff-8fff-ffffffffffff"


def test_artist_credit_is_joined(net: FakeNet) -> None:
    item = recording(title="Under Pressure")
    item["artist-credit"] = [
        {"name": "Queen", "joinphrase": " & "},
        {"name": "David Bowie"},
    ]
    net.recordings = [item]

    (match,) = net.service().search(
        Path("x.mp3"), Tags(artist="Queen & David Bowie", title="Under Pressure")
    )

    assert match.artist == "Queen & David Bowie"
    assert match.score == 100


def test_title_only_match_is_never_applied_automatically(net: FakeNet) -> None:
    net.recordings = [recording(title="Yesterday", artist="The Beatles")]

    (match,) = net.service().search(Path("Yesterday.mp3"), Tags())

    assert match.title == "Yesterday"
    assert 0 < match.score < AUTO_APPLY_SCORE


def test_file_name_search_scores_either_order(net: FakeNet) -> None:
    net.recordings = [recording()]

    (match,) = net.service().search(Path("Schrei nach Liebe - Die Ärzte.mp4"), Tags())

    assert match.score == 100


def test_no_matches(net: FakeNet) -> None:
    assert net.service().search(Path("egal.mp3"), SOURCE_TAGS) == []


def test_nothing_to_search_for_sends_no_request(net: FakeNet) -> None:
    assert net.service().search(Path("___.mp3"), Tags()) == []
    assert net.requests == []


def test_malformed_entries_are_skipped(net: FakeNet) -> None:
    broken: dict[str, Any] = {"title": "ohne id"}
    odd = recording()
    odd.update({"score": "kaputt", "releases": "nope", "artist-credit": None})
    net.recordings = [broken, odd]

    (match,) = net.service().search(Path("egal.mp3"), SOURCE_TAGS)

    assert (match.artist, match.album, match.score) == (None, None, 0)


# --- Text search: failures ---------------------------------------------------


@pytest.mark.parametrize(
    "failure", [httpx.ReadTimeout, httpx.ConnectTimeout, httpx.ConnectError, httpx.ReadError]
)
def test_timeout_and_network_errors_mean_unavailable(
    net: FakeNet, failure: type[httpx.HTTPError]
) -> None:
    net.musicbrainz_failures = [failure]

    with pytest.raises(LookupUnavailableError, match="MusicBrainz nicht erreichbar") as exc_info:
        net.service().search(Path("egal.mp3"), SOURCE_TAGS)

    assert exc_info.value.service == "MusicBrainz"
    assert len(net.requests) == 1, "no retry after a timeout"


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500),
        httpx.Response(400, json={"error": "bad query"}),
        httpx.Response(200, content=b"<html>Wartung</html>"),
        httpx.Response(200, json=["keine", "Antwort"]),
        httpx.Response(200, json={"recordings": "kaputt"}),
    ],
)
def test_unusable_answers_mean_unavailable(net: FakeNet, response: httpx.Response) -> None:
    net.musicbrainz_failures = [response]

    with pytest.raises(LookupUnavailableError):
        net.service().search(Path("egal.mp3"), SOURCE_TAGS)


# --- Rate limit --------------------------------------------------------------


def test_at_most_one_musicbrainz_request_per_second(net: FakeNet) -> None:
    service = net.service()
    sent_at: list[float] = []
    original = net.handle

    def stamp(request: httpx.Request) -> httpx.Response:
        sent_at.append(net.now)
        return original(request)

    service._client = httpx.Client(transport=httpx.MockTransport(stamp))

    for _ in range(4):
        service.search(Path("egal.mp3"), SOURCE_TAGS)

    gaps = [later - earlier for earlier, later in zip(sent_at, sent_at[1:], strict=False)]
    assert len(sent_at) == 4
    assert all(gap >= 1.0 for gap in gaps), gaps
    assert sent_at[0] == 0.0, "the first request does not wait"


def test_rate_limiter_spaces_parallel_callers() -> None:
    now = [100.0]
    waits: list[float] = []
    limiter = RateLimiter(1.0, clock=lambda: now[0], sleep=waits.append)

    for _ in range(3):  # all at the same instant, as parallel jobs would
        limiter.wait()
    now[0] += 10.0
    limiter.wait()

    assert waits == [1.0, 2.0], "the first and a late caller do not wait"


def test_rate_limiter_wait_can_be_cancelled() -> None:
    limiter = RateLimiter(30.0)
    cancel = threading.Event()
    limiter.wait(cancel)
    threading.Timer(0.05, cancel.set).start()

    with pytest.raises(CancelledError):
        limiter.wait(cancel)


@pytest.mark.parametrize("status", [503, 429])
def test_rate_limited_request_is_repeated_once(net: FakeNet, status: int) -> None:
    net.recordings = [recording()]
    net.musicbrainz_failures = [httpx.Response(status, headers={"Retry-After": "2"})]

    matches = net.service().search(Path("egal.mp3"), SOURCE_TAGS)

    assert [match.title for match in matches] == ["Schrei nach Liebe"]
    assert len(net.requests) == 2
    assert 2.0 in net.sleeps, "waited as long as the server asked"


def test_still_rate_limited_means_unavailable(net: FakeNet) -> None:
    # No Retry-After, and one far too long: the wait stays short either way.
    net.musicbrainz_failures = [
        httpx.Response(503),
        httpx.Response(503, headers={"Retry-After": "3600"}),
    ]

    with pytest.raises(LookupUnavailableError):
        net.service().search(Path("egal.mp3"), SOURCE_TAGS)

    assert len(net.requests) == 2
    assert max(net.sleeps) <= 5.0


def test_search_can_be_cancelled(net: FakeNet) -> None:
    cancel = threading.Event()
    cancel.set()

    with pytest.raises(CancelledError):
        net.service().search(Path("egal.mp3"), SOURCE_TAGS, cancel=cancel)

    assert net.requests == []


class CancelInFlight(httpx.BaseTransport):
    """Answers every request with ``answer`` and sets ``cancel`` while doing so: the
    search is cancelled while the request is on its way, as when the user switches the
    online search off. No threads and no waiting, so nothing depends on timing."""

    def __init__(self, answer: Callable[[httpx.Request], httpx.Response]) -> None:
        self.answer = answer
        self.cancel = threading.Event()
        self.requests: list[httpx.Request] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.cancel.set()
        return self.answer(request)


def cover_match() -> Match:
    """A match with a release and a release group: fetch_cover may ask twice."""
    return Match(
        artist="Die Ärzte",
        title="Schrei nach Liebe",
        album="Die Bestie in Menschengestalt",
        year="1993",
        score=100,
        source=MatchSource.TEXT,
        recording_id=RECORDING,
        release_id=ALBUM,
        release_group_id=ALBUM_GROUP,
    )


@pytest.mark.parametrize(
    "status",
    [
        httpx.codes.NOT_FOUND,  # the release has no cover: next would be the release group
        httpx.codes.SERVICE_UNAVAILABLE,  # slow down: next would be the repetition
        httpx.codes.OK,  # the answer has arrived, but is dropped
    ],
)
def test_no_new_request_starts_after_cancellation(status: int) -> None:
    def cancelled_service() -> tuple[CancelInFlight, LookupService]:
        transport = CancelInFlight(lambda request: httpx.Response(status, content=COVER_BYTES))
        return transport, LookupService(transport=transport, sleep=lambda _: None)

    transport, service = cancelled_service()
    with pytest.raises(CancelledError):
        service._request(
            lookup.COVER_ART_ARCHIVE,
            "GET",
            f"{lookup.COVER_ART_URL}/release/{ALBUM}/front-500",
            transport.cancel,
            allow_missing=True,
        )
    assert len(transport.requests) == 1, "no repetition after the cancel"

    transport, service = cancelled_service()  # the same through the public method
    with pytest.raises(CancelledError):
        service.fetch_cover(cover_match(), cancel=transport.cancel)
    assert len(transport.requests) == 1, "the release group is not asked any more"


def test_redirect_is_not_followed_after_cancellation() -> None:
    transport = CancelInFlight(
        lambda request: httpx.Response(
            307, headers={"Location": f"https://archive.org/download{request.url.path}.png"}
        )
    )
    service = LookupService(transport=transport, sleep=lambda _: None)

    with pytest.raises(CancelledError):
        service.fetch_cover(cover_match(), cancel=transport.cancel)

    assert [request.url.host for request in transport.requests] == ["coverartarchive.org"]


class Trickle(httpx.SyncByteStream):
    """An answer that arrives block by block. Before each block ``before`` runs, e.g. to
    move the fake clock on or to cancel; ``sent`` counts the blocks handed out."""

    def __init__(self, blocks: int, size: int, before: Callable[[int], None]) -> None:
        self.blocks, self.size, self.before = blocks, size, before
        self.sent = 0
        self.closed = False

    def __iter__(self) -> Iterator[bytes]:
        for index in range(self.blocks):
            self.before(index)
            self.sent += 1
            yield b" " * self.size

    def close(self) -> None:
        self.closed = True


class Clock:
    """Time that only passes on demand, for the service and its rate limiters."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def trickling_service(
    stream: Trickle, clock: Clock, headers: dict[str, str] | None = None
) -> LookupService:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers=headers, stream=stream)

    return LookupService(transport=httpx.MockTransport(answer), clock=clock, sleep=lambda _: None)


def ask_musicbrainz(service: LookupService, cancel: threading.Event | None = None) -> None:
    service._request(lookup.MUSICBRAINZ, "GET", lookup.MUSICBRAINZ_URL, cancel)


def test_slow_trickling_answer_ends_after_the_deadline() -> None:
    """Every block comes within the per-wait timeout, but the answer never ends: the
    total duration stops it."""
    clock = Clock()
    stream = Trickle(1000, 10, lambda index: setattr(clock, "now", clock.now + 9.0))
    service = trickling_service(stream, clock)

    with pytest.raises(LookupUnavailableError):
        ask_musicbrainz(service)

    blocks_in_time = int(lookup.RESPONSE_DEADLINE // 9.0)
    assert stream.sent == blocks_in_time + 1, "stopped at the first block past the deadline"
    assert stream.closed


def test_answer_in_time_is_read_completely() -> None:
    clock = Clock()
    stream = Trickle(5, 10, lambda index: setattr(clock, "now", clock.now + 1.0))
    service = trickling_service(stream, clock)

    response = service._request(lookup.MUSICBRAINZ, "GET", lookup.MUSICBRAINZ_URL, None)

    assert response is not None and response.content == b" " * 50
    assert stream.sent == 5


def test_too_large_answer_is_refused() -> None:
    block = 64 * 1024
    stream = Trickle(1000, block, lambda index: None)
    service = trickling_service(stream, Clock())

    with pytest.raises(LookupUnavailableError):
        ask_musicbrainz(service)

    assert stream.sent == lookup.MAX_JSON_BYTES // block + 1, "stopped right past 1 MB"
    assert stream.closed


def test_announced_too_large_answer_is_not_read_at_all() -> None:
    stream = Trickle(10, 10, lambda index: None)
    service = trickling_service(
        stream, Clock(), headers={"Content-Length": str(lookup.MAX_JSON_BYTES + 1)}
    )

    with pytest.raises(LookupUnavailableError):
        ask_musicbrainz(service)

    assert stream.sent == 0


def test_covers_have_their_own_size_limit() -> None:
    """Covers may be larger than JSON answers, up to MAX_COVER_BYTES."""
    png = b"\x89PNG\r\n\x1a\n"
    fits = png + b" " * (2 * lookup.MAX_JSON_BYTES)
    too_large = png + b" " * lookup.MAX_COVER_BYTES

    def service_for(content: bytes) -> LookupService:
        def answer(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=content)

        return LookupService(transport=httpx.MockTransport(answer), sleep=lambda _: None)

    cover = service_for(fits).fetch_cover(cover_match())
    assert cover is not None and len(cover.data) == len(fits)
    with pytest.raises(LookupUnavailableError):
        service_for(too_large).fetch_cover(cover_match())


def test_deadline_covers_a_chain_of_redirects() -> None:
    clock = Clock()
    hosts: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        clock.now += 20.0  # each hop is slow, but within the per-wait timeout
        target = f"https://archive.org/download/{len(hosts)}.png"
        return httpx.Response(307, headers={"Location": target})

    service = LookupService(transport=httpx.MockTransport(answer), clock=clock)

    with pytest.raises(LookupUnavailableError):
        service.fetch_cover(cover_match())

    assert hosts == ["coverartarchive.org", "archive.org"], "no third hop after 30 s"


def test_cancel_in_the_middle_of_an_answer_drops_it_at_once() -> None:
    cancel = threading.Event()

    def before(index: int) -> None:
        if index == 2:
            cancel.set()  # switched off while the third block is on its way

    stream = Trickle(1000, 10, before)
    service = trickling_service(stream, Clock())

    with pytest.raises(CancelledError):
        ask_musicbrainz(service, cancel)

    assert stream.sent == 3, "no block is read after the cancel"
    assert stream.closed


def test_redirect_is_followed_without_cancellation() -> None:
    """The control: the same redirect does lead to the archive."""
    hosts: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "coverartarchive.org":
            target = f"https://archive.org/download{request.url.path}.png"
            return httpx.Response(307, headers={"Location": target})
        return httpx.Response(200, content=COVER_BYTES)

    service = LookupService(transport=httpx.MockTransport(answer), sleep=lambda _: None)

    cover = service.fetch_cover(cover_match(), cancel=threading.Event())

    assert cover is not None and cover.data == COVER_BYTES
    assert hosts == ["coverartarchive.org", "archive.org"]


# --- AcoustID ----------------------------------------------------------------


def acoustid_result(score: float, *recording_ids: str) -> dict[str, Any]:
    return {"id": "x", "score": score, "recordings": [{"id": mbid} for mbid in recording_ids]}


def test_without_key_only_the_text_search_runs(
    net: FakeNet, fake_fingerprint: list[Path], caplog: pytest.LogCaptureFixture
) -> None:
    net.recordings = [recording()]

    with caplog.at_level(logging.WARNING):
        matches = net.service().search(Path("egal.mp3"), SOURCE_TAGS)

    assert [match.source for match in matches] == [MatchSource.TEXT]
    assert fake_fingerprint == [], "no fingerprint without a key"
    assert net.sent_to("api.acoustid.org") == []
    assert caplog.records == [], "a missing key is not worth a warning"


@pytest.mark.parametrize("value", ["", "   "])
def test_empty_key_counts_as_missing(
    net: FakeNet, fake_fingerprint: list[Path], monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv(lookup.ACOUSTID_KEY_ENV, value)

    net.service().search(Path("egal.mp3"), SOURCE_TAGS)

    assert lookup.acoustid_key() is None
    assert fake_fingerprint == []


def test_with_key_the_fingerprint_is_searched_too(
    net: FakeNet, fake_fingerprint: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(lookup.ACOUSTID_KEY_ENV, f"  {SECRET_KEY}\n")
    net.acoustid = {
        "status": "ok",
        "results": [
            acoustid_result(0.97, RECORDING),
            acoustid_result(0.41, OTHER_RECORDING, "kein-mbid"),
        ],
    }
    net.recordings = [recording(), recording(OTHER_RECORDING, "Ganz was anderes", "Wer anders")]
    path = Path("Aufnahme 7.wav")

    matches = net.service().search(path, Tags())

    assert fake_fingerprint == [path]
    assert [(match.recording_id, match.score, match.source) for match in matches] == [
        (RECORDING, 97, MatchSource.FINGERPRINT),
        (OTHER_RECORDING, 41, MatchSource.FINGERPRINT),
    ]
    assert matches[0].tags == FOUND_TAGS

    (acoustid_request,) = net.sent_to("api.acoustid.org")
    assert acoustid_request.method == "POST"
    form = parse_qs(acoustid_request.content.decode("ascii"))
    assert form == {
        "client": [SECRET_KEY],
        "format": ["json"],
        "meta": ["recordingids"],
        "duration": ["187"],
        "fingerprint": ["AQAAfingerprint"],
    }
    by_id, by_text = net.sent_to("musicbrainz.org")
    assert query_of(by_id) == f"rid:({RECORDING} OR {OTHER_RECORDING})"
    assert query_of(by_text).startswith("recording:(aufnahme 7)")


def test_fingerprint_and_text_matches_are_merged(
    net: FakeNet, fake_fingerprint: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(lookup.ACOUSTID_KEY_ENV, SECRET_KEY)
    net.acoustid = {"status": "ok", "results": [acoustid_result(0.6, RECORDING)]}
    net.recordings = [recording(), recording(OTHER_RECORDING, "Schrei nach Liebe (Live)")]

    matches = net.service().search(Path("egal.mp3"), SOURCE_TAGS)

    # The same recording is listed once, with the better of both scores.
    assert [(match.recording_id, match.score) for match in matches][0] == (RECORDING, 100)
    assert sorted(match.recording_id for match in matches) == [RECORDING, OTHER_RECORDING]


@pytest.mark.parametrize(
    "acoustid",
    [
        httpx.ReadTimeout,
        {"status": "error", "error": {"code": 4, "message": f"invalid API key {SECRET_KEY}"}},
        {"status": "ok", "results": []},
    ],
)
def test_failing_fingerprint_search_falls_back_to_text(
    net: FakeNet,
    fake_fingerprint: list[Path],
    monkeypatch: pytest.MonkeyPatch,
    acoustid: dict[str, Any] | type[httpx.HTTPError],
) -> None:
    monkeypatch.setenv(lookup.ACOUSTID_KEY_ENV, SECRET_KEY)
    net.acoustid = acoustid
    net.acoustid_status = (
        400 if isinstance(acoustid, dict) and acoustid["status"] == "error" else 200
    )
    net.recordings = [recording()]

    matches = net.service().search(Path("egal.mp3"), SOURCE_TAGS)

    assert [(match.source, match.score) for match in matches] == [(MatchSource.TEXT, 100)]


def test_missing_fpcalc_falls_back_to_text(
    net: FakeNet, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def not_found(name: str) -> Path:
        raise FfmpegNotFoundError(name)

    monkeypatch.setenv(lookup.ACOUSTID_KEY_ENV, SECRET_KEY)
    monkeypatch.setattr(lookup, "find_binary", not_found)
    net.recordings = [recording()]

    matches = net.service().search(tmp_path / "egal.mp3", SOURCE_TAGS)

    assert len(matches) == 1
    assert net.sent_to("api.acoustid.org") == []


@pytest.mark.parametrize("failing", ["acoustid-error", "acoustid-timeout", "offline", "ok"])
def test_key_never_appears_in_logs_urls_or_errors(
    net: FakeNet,
    fake_fingerprint: list[Path],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    failing: str,
) -> None:
    monkeypatch.setenv(lookup.ACOUSTID_KEY_ENV, SECRET_KEY)
    net.recordings = [recording()]
    net.acoustid = {"status": "ok", "results": [acoustid_result(0.9, RECORDING)]}
    if failing == "acoustid-error":
        net.acoustid_status = 400
        net.acoustid = {"status": "error", "error": {"code": 4, "message": f"bad {SECRET_KEY}"}}
    elif failing == "acoustid-timeout":
        net.acoustid = httpx.ReadTimeout
    elif failing == "offline":
        net.offline = True

    messages: list[str] = []
    with caplog.at_level(logging.DEBUG):  # all loggers, including httpx's own
        try:
            matches = net.service().search(Path("egal.mp3"), SOURCE_TAGS)
            messages.append(repr(matches))
        except LookupUnavailableError as exc:
            messages += [str(exc), repr(exc), repr(exc.__cause__)]

    assert net.sent_to("api.acoustid.org"), "precondition: the key was used"
    assert SECRET_KEY not in caplog.text
    assert all(SECRET_KEY not in message for message in messages)
    assert all(SECRET_KEY not in str(request.url) for request in net.requests)
    assert all(SECRET_KEY not in str(request.headers) for request in net.requests)


@pytest.mark.ffmpeg
def test_fpcalc_fingerprints_a_file(make_audio: Callable[..., Path]) -> None:
    try:
        find_binary("fpcalc")
    except FfmpegNotFoundError:
        if binaries_required():
            pytest.fail(f"fpcalc nicht gefunden, aber {REQUIRE_BINARIES_ENV}=1 verlangt es")
        pytest.skip("fpcalc nicht gefunden (vendor/ oder PATH)")
    source = make_audio("Ton Ü 東京.mp3", duration=12.0)

    found = lookup.fingerprint(source)

    assert found is not None
    assert found.duration == 12
    assert len(found.fingerprint) > 20
    assert found.fingerprint not in repr(found)


def test_fingerprint_of_an_unreadable_file_is_none(tmp_path: Path) -> None:
    text = tmp_path / "Kein Audio.mp3"
    text.write_text("kein Audio", encoding="utf-8")

    assert lookup.fingerprint(text) is None


# --- Cover Art Archive -------------------------------------------------------


def a_match(**changes: Any) -> Match:
    values: dict[str, Any] = {
        "artist": "Die Ärzte",
        "title": "Schrei nach Liebe",
        "album": "Die Bestie in Menschengestalt",
        "year": "1993",
        "score": 100,
        "source": MatchSource.TEXT,
        "recording_id": RECORDING,
        "release_id": ALBUM,
        "release_group_id": ALBUM_GROUP,
    }
    return Match(**{**values, **changes})


def test_cover_of_the_release_in_500_pixels(net: FakeNet) -> None:
    net.covers[f"/release/{ALBUM}/front-500"] = COVER_BYTES

    cover = net.service().fetch_cover(a_match())

    assert cover == Cover(COVER_BYTES, PNG)
    # The archive redirects to the image; no MusicBrainz request is needed.
    assert [request.url.host for request in net.requests] == ["coverartarchive.org", "archive.org"]


def test_cover_falls_back_to_the_release_group(net: FakeNet) -> None:
    net.covers[f"/release-group/{ALBUM_GROUP}/front-500"] = COVER_BYTES

    assert net.service().fetch_cover(a_match()) == Cover(COVER_BYTES, PNG)


@pytest.mark.parametrize("data", [None, b"<html>kein Bild</html>"])
def test_no_or_unusable_cover_is_none(net: FakeNet, data: bytes | None) -> None:
    if data is not None:
        net.covers[f"/release/{ALBUM}/front-500"] = data

    assert net.service().fetch_cover(a_match()) is None
    assert net.service().fetch_cover(a_match(release_id=None, release_group_id=None)) is None


def test_cover_archive_unreachable(net: FakeNet) -> None:
    net.cover_archive_down = True

    with pytest.raises(LookupUnavailableError, match="Cover Art Archive nicht erreichbar"):
        net.service().fetch_cover(a_match())


# --- convert with lookup -----------------------------------------------------

OLD_TAGS = {
    "artist": "die ärzte",
    "title": "schrei nach liebe",
    "album": "Mixtape",
    "genre": "Punk",
}


@pytest.mark.ffmpeg
def test_convert_applies_the_best_match_and_its_cover(
    net: FakeNet, make_audio: Callable[..., Path]
) -> None:
    source = make_audio("Lied.mp3", duration=1, tags=OLD_TAGS, cover=True)
    net.recordings = [recording()]
    net.covers[f"/release/{ALBUM}/front-500"] = COVER_BYTES

    result = convert(source, AudioFormat.FLAC, lookup=True)

    assert result.output is not None
    assert result.notices == ()
    assert read_tags(result.output) == FOUND_TAGS
    assert read_cover(result.output) == Cover(COVER_BYTES, PNG)


@pytest.mark.ffmpeg
def test_convert_keeps_source_cover_if_the_archive_has_none(
    net: FakeNet, make_audio: Callable[..., Path]
) -> None:
    source = make_audio("Lied.mp3", duration=1, tags=OLD_TAGS, cover=True)
    net.recordings = [recording()]

    result = convert(source, AudioFormat.FLAC, lookup=True)

    assert result.output is not None
    assert read_tags(result.output) == FOUND_TAGS
    assert read_cover(result.output) == read_cover(source)
    assert result.notices == ()


@pytest.mark.ffmpeg
def test_manual_values_win_over_the_match(
    net: FakeNet, make_audio: Callable[..., Path], make_image: Callable[..., Path]
) -> None:
    source = make_audio("Lied.mp3", duration=1, tags=OLD_TAGS)
    image = make_image("Eigenes.png")
    net.recordings = [recording()]
    net.covers[f"/release/{ALBUM}/front-500"] = COVER_BYTES

    result = convert(
        source,
        AudioFormat.M4A,
        lookup=True,
        tags=Tags(album="Mein Album", year=""),
        cover_image=image,
    )

    assert result.output is not None
    assert read_tags(result.output) == Tags(
        artist="Die Ärzte", title="Schrei nach Liebe", album="Mein Album"
    )
    assert read_cover(result.output) == Cover(image.read_bytes(), PNG)
    assert net.sent_to("coverartarchive.org") == [], "own cover: none is downloaded"


@pytest.mark.ffmpeg
@pytest.mark.parametrize("found", [[], [recording(title="Schrei nach Liebe (Live in Köln 2019)")]])
def test_convert_ignores_missing_or_weak_matches(
    net: FakeNet, make_audio: Callable[..., Path], found: list[dict[str, Any]]
) -> None:
    source = make_audio("Lied.mp3", duration=1, tags=OLD_TAGS)
    net.recordings = found
    net.covers[f"/release/{ALBUM}/front-500"] = COVER_BYTES

    result = convert(source, AudioFormat.OGG, lookup=True)

    assert result.output is not None
    assert read_tags(result.output) == Tags(
        artist="die ärzte", title="schrei nach liebe", album="Mixtape"
    )
    assert read_cover(result.output) is None
    assert result.notices == (
        "Kein sicherer Online-Treffer für Lied.mp3, Metadaten aus der Quelldatei übernommen.",
    )


@pytest.mark.ffmpeg
@pytest.mark.parametrize("failure", ["offline", "timeout", "rate-limit"])
def test_convert_offline_keeps_source_tags_with_a_notice(
    net: FakeNet, make_audio: Callable[..., Path], failure: str
) -> None:
    source = make_audio("Lied.mp3", duration=1, tags=OLD_TAGS, cover=True)
    if failure == "offline":
        net.offline = True
    elif failure == "timeout":
        net.musicbrainz_failures = [httpx.ConnectTimeout]
    else:
        net.musicbrainz_failures = [httpx.Response(503), httpx.Response(503)]

    result = convert(source, AudioFormat.FLAC, lookup=True)

    assert result.output is not None and result.output.is_file()
    assert result.notices == (UNAVAILABLE_NOTICE,)
    assert UNAVAILABLE_NOTICE.startswith(
        "MusicBrainz nicht erreichbar, Metadaten aus der Quelldatei übernommen"
    )
    assert read_tags(result.output) == Tags(
        artist="die ärzte", title="schrei nach liebe", album="Mixtape"
    )
    assert read_cover(result.output) == read_cover(source)


@pytest.mark.ffmpeg
def test_convert_with_unreachable_cover_archive_still_applies_tags(
    net: FakeNet, make_audio: Callable[..., Path]
) -> None:
    source = make_audio("Lied.mp3", duration=1, tags=OLD_TAGS, cover=True)
    net.recordings = [recording()]
    net.cover_archive_down = True

    result = convert(source, AudioFormat.FLAC, lookup=True)

    assert result.output is not None
    assert read_tags(result.output) == FOUND_TAGS
    assert read_cover(result.output) == read_cover(source)
    assert result.notices == (lookup.COVER_UNAVAILABLE_NOTICE,)


@pytest.mark.ffmpeg
def test_convert_without_lookup_sends_nothing(
    net: FakeNet, make_audio: Callable[..., Path]
) -> None:
    source = make_audio("Lied.mp3", duration=1, tags=OLD_TAGS)

    convert(source, AudioFormat.FLAC)

    assert net.requests == []


# --- Job queue ---------------------------------------------------------------


@pytest.mark.ffmpeg
def test_queue_status_is_untouched_when_the_service_is_unreachable(
    net: FakeNet, make_audio: Callable[..., Path]
) -> None:
    sources = [make_audio(f"Lied {i}.wav", duration=1, tags=OLD_TAGS) for i in range(3)]
    net.offline = True

    with JobQueue(max_workers=3) as queue:
        queue.add(sources, ExportSettings(AudioFormat.MP3, lookup=True))
        queue.wait()
        queue.start()
        queue.wait()
        jobs = queue.jobs()
        status = queue.status()

    assert [job.state for job in jobs] == [JobState.DONE] * 3
    assert all(job.error is None and job.notices == (UNAVAILABLE_NOTICE,) for job in jobs)
    assert (status.phase, status.failed, status.label) == (QueuePhase.DONE, 0, "FERTIG")
    for job in jobs:
        assert job.output is not None
        assert read_tags(job.output).album == "Mixtape"


@pytest.mark.ffmpeg
def test_parallel_jobs_share_the_rate_limit(net: FakeNet, make_audio: Callable[..., Path]) -> None:
    sources = [make_audio(f"Lied {i}.wav", duration=1, tags=OLD_TAGS) for i in range(3)]
    net.recordings = [recording()]

    with JobQueue(max_workers=3) as queue:
        queue.add(sources, ExportSettings(AudioFormat.MP3, lookup=True))
        queue.wait()
        queue.start()
        queue.wait()
        jobs = queue.jobs()

    assert all(job.state is JobState.DONE and job.notices == () for job in jobs)
    assert len(net.sent_to("musicbrainz.org")) == 3
    # Three requests: the second and third had to wait for their turn.
    assert len([seconds for seconds in net.sleeps if seconds >= 1.0]) == 2


# --- CLI ---------------------------------------------------------------------


@pytest.mark.ffmpeg
def test_cli_lookup_lists_the_matches(
    net: FakeNet, make_audio: Callable[..., Path], capsys: pytest.CaptureFixture[str]
) -> None:
    source = make_audio("Lied Ü.mp3", duration=1, tags=OLD_TAGS)
    net.recordings = [
        recording(),
        recording(OTHER_RECORDING, "Schrei nach Liebe (Live)", releases=()),
    ]

    assert cli.main(["lookup", str(source)]) == cli.EXIT_OK

    captured = capsys.readouterr()
    assert captured.out.splitlines() == [
        " 1  100  Die Ärzte – Schrei nach Liebe · Die Bestie in Menschengestalt (1993)",
        " 2   87  Die Ärzte – Schrei nach Liebe (Live) · ? (1993)",
    ]
    assert captured.err == ""


@pytest.mark.ffmpeg
def test_cli_lookup_uses_the_file_name_and_marks_fingerprint_matches(
    net: FakeNet,
    fake_fingerprint: list[Path],
    make_audio: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = make_audio("Die Ärzte - Schrei nach Liebe.wav", duration=1)
    monkeypatch.setenv(lookup.ACOUSTID_KEY_ENV, SECRET_KEY)
    net.acoustid = {"status": "ok", "results": [acoustid_result(0.95, OTHER_RECORDING)]}
    net.recordings = [
        recording(),
        recording(OTHER_RECORDING, "Schrei nach Liebe", "Die Toten Hosen"),
    ]

    assert cli.main(["lookup", str(source)]) == cli.EXIT_OK

    captured = capsys.readouterr()
    lines = captured.out.splitlines()
    assert lines[0].startswith(" 1  100  Die Ärzte – Schrei nach Liebe")
    assert lines[1].startswith(" 2   95  Die Toten Hosen – Schrei nach Liebe")
    assert lines[1].endswith("[Fingerabdruck]") and not lines[0].endswith("]")
    assert SECRET_KEY not in captured.out + captured.err


@pytest.mark.ffmpeg
def test_cli_lookup_without_matches(
    net: FakeNet, make_audio: Callable[..., Path], capsys: pytest.CaptureFixture[str]
) -> None:
    source = make_audio("Lied.mp3", duration=1, tags=OLD_TAGS)

    assert cli.main(["lookup", str(source)]) == cli.EXIT_OK

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Keine Treffer für Lied.mp3." in captured.err


@pytest.mark.ffmpeg
def test_cli_lookup_offline(
    net: FakeNet, make_audio: Callable[..., Path], capsys: pytest.CaptureFixture[str]
) -> None:
    source = make_audio("Lied.mp3", duration=1, tags=OLD_TAGS)
    net.offline = True

    assert cli.main(["lookup", str(source)]) == cli.EXIT_ERROR

    assert "Fehler: MusicBrainz nicht erreichbar." in capsys.readouterr().err


def test_cli_lookup_missing_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["lookup", str(tmp_path / "fehlt.mp3")]) == cli.EXIT_ERROR

    assert "Fehler: Datei nicht gefunden" in capsys.readouterr().err


@pytest.mark.ffmpeg
def test_cli_convert_with_lookup(
    net: FakeNet, make_audio: Callable[..., Path], capsys: pytest.CaptureFixture[str]
) -> None:
    source = make_audio("Lied.mp3", duration=1, tags=OLD_TAGS)
    net.recordings = [recording()]
    net.covers[f"/release/{ALBUM}/front-500"] = COVER_BYTES

    assert cli.main(["convert", str(source), "-f", "flac", "--lookup", "--year", "2001"]) == 0

    captured = capsys.readouterr()
    output = Path(captured.out.strip())
    assert read_tags(output) == Tags(
        artist="Die Ärzte", title="Schrei nach Liebe", album=FOUND_TAGS.album, year="2001"
    )
    assert read_cover(output) == Cover(COVER_BYTES, PNG)
    assert "Hinweis" not in captured.err


@pytest.mark.ffmpeg
def test_cli_convert_with_lookup_offline_succeeds_with_a_notice(
    net: FakeNet, make_audio: Callable[..., Path], capsys: pytest.CaptureFixture[str]
) -> None:
    source = make_audio("Lied.mp3", duration=1, tags=OLD_TAGS)
    net.offline = True

    assert cli.main(["convert", str(source), "-f", "flac", "--lookup"]) == cli.EXIT_OK

    captured = capsys.readouterr()
    assert Path(captured.out.strip()).is_file()
    assert "Fertig: 1 Datei konvertiert." in captured.err
    assert f"Hinweis: {UNAVAILABLE_NOTICE}" in captured.err


# --- Real requests (uv run pytest -m online) ---------------------------------


@contextmanager
def live_service() -> Iterator[LookupService]:
    """The real service. Only checks that the answers are plausible, never values that
    change in the database; a busy or slow service (HTTP 503 or 429, time-out) skips
    the test instead of failing it. Any other failure still fails."""
    service = LookupService()
    statuses: list[int] = []
    service._client.event_hooks["response"].append(
        lambda response: statuses.append(response.status_code)
    )
    try:
        yield service
    except LookupUnavailableError as exc:
        cause = exc.__cause__
        busy = {httpx.codes.SERVICE_UNAVAILABLE, httpx.codes.TOO_MANY_REQUESTS} & set(statuses)
        slow = isinstance(cause, httpx.TimeoutException) or (
            isinstance(cause, lookup.ResponseLimitError) and "longer" in str(cause)
        )
        if busy or slow:
            pytest.skip(f"Dienst ausgelastet oder zu langsam: {exc} ({cause!r}, {statuses})")
        raise
    finally:
        service.close()


def plausible(matches: list[Match]) -> None:
    assert matches, "MusicBrainz knows this one"
    assert all(match.artist and match.title and match.recording_id for match in matches)
    assert any("bohemian rhapsody" in (match.title or "").lower() for match in matches)
    assert 0 <= matches[0].score <= 100


@pytest.mark.online
def test_online_text_search_and_cover() -> None:
    with live_service() as service:
        matches = service.search(Path("egal.mp3"), Tags(artist="Queen", title="Bohemian Rhapsody"))
        plausible(matches)

        # Some releases have no front cover; one of the matches does.
        cover = next(
            (found for match in matches[:5] if (found := service.fetch_cover(match))), None
        )

    assert cover is not None, "no cover for any of the first matches"
    assert cover.mime in (JPEG, PNG) and len(cover.data) > 1000


@pytest.mark.online
def test_online_file_name_search() -> None:
    with live_service() as service:
        matches = service.search(
            Path("03 Queen - Bohemian Rhapsody (Official Video) [HD].mp4"), Tags()
        )

    plausible(matches)


@pytest.mark.online
def test_online_search_without_result() -> None:
    with live_service() as service:
        assert service.search(Path("x.mp3"), Tags(title="qqxzzv jkwwpq zzyxq")) == []


@pytest.mark.online
@pytest.mark.ffmpeg
def test_online_acoustid_accepts_key_and_fingerprint(make_audio: Callable[..., Path]) -> None:
    key = lookup.acoustid_key()
    if key is None:
        pytest.skip(f"{lookup.ACOUSTID_KEY_ENV} ist nicht gesetzt")
    source = make_audio("Sinus.mp3", duration=20.0)

    # A sine tone matches nothing; the point is that AcoustID accepts the request.
    with live_service() as service:
        assert service._search_fingerprint(source, key, None) == []
