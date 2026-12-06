"""Online metadata search: MusicBrainz, AcoustID and the Cover Art Archive.

The text search asks MusicBrainz for recordings matching artist and title of the
file, or its file name if it has no title tag. With an AcoustID key (environment
variable TONSPUR_ACOUSTID_KEY) the file is additionally identified by its audio
fingerprint, computed with fpcalc. Without a key only the text search runs.

MusicBrainz gets at most one request per second and a User-Agent with a contact
URL. The AcoustID key is sent in the request body only and is never logged.

All of this blocks on the network: never call it from the GUI thread.
"""

import difflib
import json
import logging
import os
import re
import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from importlib.metadata import version
from pathlib import Path
from typing import Any

import httpx

from tonspur.core.cover import MAX_COVER_BYTES, Cover, sniff_mime
from tonspur.core.errors import (
    CancelledError,
    FfmpegNotFoundError,
    LookupUnavailableError,
    MetadataError,
)
from tonspur.core.ffmpeg import CREATIONFLAGS, find_binary
from tonspur.core.i18n import N_, Message
from tonspur.core.metadata import YEAR_PATTERN, Tags, read_tags, tags_from_probe
from tonspur.core.probe import probe

logger = logging.getLogger(__name__)

REPO_URL = "https://github.com/Konstantin-debug-2214/TONSPUR"
"""Contact address in the User-Agent, as MusicBrainz asks for."""

ACOUSTID_KEY_ENV = "TONSPUR_ACOUSTID_KEY"

MUSICBRAINZ = "MusicBrainz"
ACOUSTID = "AcoustID"
COVER_ART_ARCHIVE = "Cover Art Archive"

MUSICBRAINZ_URL = "https://musicbrainz.org/ws/2/recording"
ACOUSTID_URL = "https://api.acoustid.org/v2/lookup"
COVER_ART_URL = "https://coverartarchive.org"

ALLOWED_HOSTS = frozenset({"musicbrainz.org", "api.acoustid.org", "coverartarchive.org"})
COVER_IMAGE_DOMAIN = "archive.org"
"""The Cover Art Archive keeps its images at the Internet Archive and redirects there
(archive.org, then a storage host such as ia800300.us.archive.org)."""

COVER_SIZE = 500
"""Edge length in pixels of the thumbnail requested from the Cover Art Archive."""

# Seconds between two requests. MusicBrainz allows one per second (a little margin
# keeps two requests from arriving closer than that), AcoustID three.
MUSICBRAINZ_INTERVAL = 1.1
ACOUSTID_INTERVAL = 0.4

REQUEST_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
"""Longest single wait without data: 5 s to connect, 10 s for anything else. It does
not limit the total duration; RESPONSE_DEADLINE does."""

RESPONSE_DEADLINE = 30.0
"""Seconds one request may take with its redirects and its answer. Checked before each
request or redirect and after each block of the answer; the wait in between is limited
by REQUEST_TIMEOUT. The headers of an answer are not covered (see CLAUDE.md)."""

MAX_JSON_BYTES = 1024 * 1024
"""Largest answer of MusicBrainz or AcoustID (1 MB); real answers are far smaller."""
# Covers: MAX_COVER_BYTES (10 MB) from cover.py.

_MAX_REDIRECTS = 5
_UNENCODED_HEADERS = {"content-encoding", "content-length", "transfer-encoding"}

# A rate-limited request (HTTP 429 or 503) is repeated once, after at most this long.
_MAX_RETRY_DELAY = 5.0

DEFAULT_LIMIT = 10
"""Number of matches a search returns."""

AUTO_APPLY_SCORE = 90
"""Score from which the best match is applied without asking (convert --lookup)."""

# Only marked; shown with _() or kept as a notice with Message().
UNAVAILABLE_NOTICE = N_("MusicBrainz nicht erreichbar, Metadaten aus der Quelldatei übernommen.")
COVER_UNAVAILABLE_NOTICE = N_(
    "Cover Art Archive nicht erreichbar, es wurde kein Cover aus der Online-Suche übernommen."
)

# A match that agrees in the title only (artist unknown) never reaches AUTO_APPLY_SCORE:
# too many different recordings share a title.
_TITLE_ONLY_FACTOR = 0.8

# Recordings asked from MusicBrainz per fingerprint lookup.
_MAX_FINGERPRINT_RECORDINGS = 5

_FPCALC_TIMEOUT = 60.0

_MBID_PATTERN = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def user_agent() -> str:
    return f"Tonspur/{version('tonspur')} ( {REPO_URL} )"


def host_allowed(url: httpx.URL) -> bool:
    """Whether Tonspur may send a request to ``url``: HTTPS to MusicBrainz, AcoustID or
    the Cover Art Archive, or to the Internet Archive where its images live."""
    host = url.host
    return url.scheme == "https" and (
        host in ALLOWED_HOSTS
        or host == COVER_IMAGE_DOMAIN
        or host.endswith("." + COVER_IMAGE_DOMAIN)
    )


def _is_image_host(host: str) -> bool:
    return host == COVER_IMAGE_DOMAIN or host.endswith("." + COVER_IMAGE_DOMAIN)


REDIRECT_TARGETS: dict[str, Callable[[str], bool]] = {
    MUSICBRAINZ: lambda host: host == "musicbrainz.org",
    COVER_ART_ARCHIVE: lambda host: host == "coverartarchive.org" or _is_image_host(host),
}
"""Where a redirect of each service may lead (HTTPS only). AcoustID is missing on
purpose: its requests carry the API key in the body and follow no redirect at all."""

_CONFIDENTIAL_HEADERS = {"authorization", "proxy-authorization", "cookie"}


def redirect_allowed(service: str, url: httpx.URL) -> bool:
    """Whether a redirect of ``service`` may lead to ``url``."""
    targets = REDIRECT_TARGETS.get(service)
    return targets is not None and url.scheme == "https" and targets(url.host)


def _without_secrets(redirect: httpx.Request, previous: httpx.Request) -> httpx.Request:
    """``redirect`` as it may be sent: on a change of host, never with a body or
    confidential headers, whatever the status code asked for."""
    if redirect.url.host == previous.url.host:
        return redirect
    headers = [
        (name, value)
        for name, value in redirect.headers.multi_items()
        if name.lower() not in _CONFIDENTIAL_HEADERS | _UNENCODED_HEADERS | {"content-type"}
    ]
    return httpx.Request("GET", redirect.url, headers=headers, extensions=redirect.extensions)


class HostNotAllowedError(httpx.RequestError):
    """A request (or a redirect) would have gone to a host that is not allowed."""


class RedirectNotAllowedError(httpx.RequestError):
    """A service redirected somewhere its requests may not go (see REDIRECT_TARGETS)."""


class ResponseLimitError(httpx.RequestError):
    """An answer took longer than RESPONSE_DEADLINE or was larger than allowed."""


_CANCEL_EXTENSION = "tonspur.cancel"
"""Request extension that carries the cancel event; httpx copies the extensions of a
request into the request of each redirect, so the hook sees it there as well."""


def _check_request(request: httpx.Request) -> None:
    """Event hook: runs before every request, redirects included. Nothing is sent once
    the search was cancelled, and nothing goes to a host that is not allowed."""
    cancel = request.extensions.get(_CANCEL_EXTENSION)
    if isinstance(cancel, threading.Event) and cancel.is_set():
        raise CancelledError()
    if not host_allowed(request.url):
        raise HostNotAllowedError(f"host not allowed: {request.url.host}", request=request)


def acoustid_key() -> str | None:
    """The AcoustID API key from the environment, or None. Never log the result."""
    return os.environ.get(ACOUSTID_KEY_ENV, "").strip() or None


def unmatched_notice(name: str) -> Message:
    return Message(
        "Kein sicherer Online-Treffer für {name}, Metadaten aus der Quelldatei übernommen.",
        name=name,
    )


# --- Matches -----------------------------------------------------------------


class MatchSource(StrEnum):
    TEXT = "text"
    FINGERPRINT = "fingerprint"


@dataclass(frozen=True)
class Match:
    """One recording found online."""

    artist: str | None
    title: str | None
    album: str | None
    year: str | None
    score: int
    """0..100: how well the recording fits the file."""
    source: MatchSource
    recording_id: str
    release_id: str | None = None
    """MusicBrainz release of ``album``, used to find the cover."""
    release_group_id: str | None = None

    @property
    def tags(self) -> Tags:
        return Tags(artist=self.artist, title=self.title, album=self.album, year=self.year)


# --- Text query --------------------------------------------------------------


@dataclass(frozen=True)
class TextQuery:
    """A MusicBrainz search and what its results are compared with."""

    lucene: str
    readings: tuple[tuple[str | None, str], ...] = ()
    """Possible (artist, title) readings of the file; artist None = unknown."""
    text: str | None = None
    """Free text (a file name that does not split into artist and title)."""


_LUCENE_SPECIAL = re.compile(r'([+\-!(){}\[\]^"~*?:\\/&|])')
_TRACK_NUMBER = re.compile(r"^\d{1,3}\s*[.\-_)]?\s+(?=\S)")
_SQUARE_BRACKETS = re.compile(r"\[[^\]]*\]")
_VIDEO_NOTES = re.compile(
    r"\((?:[^)]*\b)?(?:official|offiziell\w*|video|audio|lyrics?|hd|hq|4k)\b[^)]*\)", re.IGNORECASE
)
_NAME_SEPARATOR = re.compile(r"\s+[-–—]\s+")


def _terms(text: str) -> str:
    """``text`` as a group of search terms. Lower case keeps words such as AND or
    NOT from acting as operators."""
    escaped = _LUCENE_SPECIAL.sub(r"\\\1", text.lower())
    return f"({escaped})"


def _clean_stem(stem: str) -> str:
    text = stem.replace("_", " ")
    text = _SQUARE_BRACKETS.sub(" ", text)
    text = _VIDEO_NOTES.sub(" ", text)
    text = _TRACK_NUMBER.sub("", text.strip())
    return " ".join(text.split())


def _searchable(text: str | None) -> str | None:
    """``text`` if it contains anything to search for."""
    text = (text or "").strip()
    return text if re.search(r"\w", text) else None


def build_query(tags: Tags, stem: str) -> TextQuery | None:
    """The text search for a file with ``tags`` and the file name ``stem``.

    Uses artist and title of the tags; without a title tag the file name, read as
    "artist - title" (either way round) if it contains a dash. None if there is
    nothing to search for.
    """
    title = _searchable(tags.title)
    if title is not None:
        artist = _searchable(tags.artist)
        lucene = f"recording:{_terms(title)}"
        if artist is not None:
            lucene += f" AND artist:{_terms(artist)}"
        return TextQuery(lucene=lucene, readings=((artist, title),))

    name = _clean_stem(stem)
    parts = [part for part in _NAME_SEPARATOR.split(name, maxsplit=1) if _searchable(part)]
    if len(parts) == 2:
        first, second = parts
        lucene = (
            f"(recording:{_terms(second)} AND artist:{_terms(first)}) OR "
            f"(recording:{_terms(first)} AND artist:{_terms(second)})"
        )
        return TextQuery(lucene=lucene, readings=((first, second), (second, first)))
    if _searchable(name) is None:
        return None
    return TextQuery(lucene=f"recording:{_terms(name)} OR artist:{_terms(name)}", text=name)


def _normalized(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", text.casefold()).split())


def _ratio(expected: str | None, found: str | None) -> float:
    if not expected or not found:
        return 0.0
    return difflib.SequenceMatcher(None, _normalized(expected), _normalized(found)).ratio()


def _similarity(query: TextQuery, artist: str | None, title: str | None) -> float:
    """0..1: how well a found recording fits what was searched for."""
    values = [0.0]
    for expected_artist, expected_title in query.readings:
        if expected_artist is None:
            values.append(_ratio(expected_title, title) * _TITLE_ONLY_FACTOR)
        else:
            values.append(min(_ratio(expected_title, title), _ratio(expected_artist, artist)))
    if query.text is not None:
        values.append(_ratio(query.text, title) * _TITLE_ONLY_FACTOR)
        if artist and title:
            values.append(_ratio(query.text, f"{artist} {title}"))
            values.append(_ratio(query.text, f"{title} {artist}"))
    return max(values)


# --- MusicBrainz answers -----------------------------------------------------

_PRIMARY_TYPE_RANK = {"Album": 0, "EP": 1, "Single": 2}


def _text(value: Any) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _year(value: Any) -> str | None:
    text = value[:4] if isinstance(value, str) else ""
    return text if YEAR_PATTERN.fullmatch(text) else None


def _artist_name(credits: Any) -> str | None:
    if not isinstance(credits, list):
        return None
    parts = []
    for credit in credits:
        if isinstance(credit, dict):
            parts.append(f"{credit.get('name') or ''}{credit.get('joinphrase') or ''}")
    return "".join(parts).strip() or None


def _release_rank(release: dict[str, Any]) -> tuple[bool, bool, int, str]:
    """Sort key: official studio albums first, then the earliest release."""
    group = release.get("release-group")
    group = group if isinstance(group, dict) else {}
    return (
        release.get("status") != "Official",
        bool(group.get("secondary-types")),
        _PRIMARY_TYPE_RANK.get(str(group.get("primary-type")), 3),
        _text(release.get("date")) or "9999",
    )


def _parse_recording(recording: Any, score: int, source: MatchSource) -> Match | None:
    if not isinstance(recording, dict) or not isinstance(recording.get("id"), str):
        return None
    releases = [item for item in recording.get("releases") or [] if isinstance(item, dict)]
    release = min(releases, key=_release_rank) if releases else {}
    group = release.get("release-group")
    group = group if isinstance(group, dict) else {}
    return Match(
        artist=_artist_name(recording.get("artist-credit")),
        title=_text(recording.get("title")),
        album=_text(release.get("title")),
        year=_year(release.get("date")) or _year(recording.get("first-release-date")),
        score=max(0, min(score, 100)),
        source=source,
        recording_id=recording["id"],
        release_id=_text(release.get("id")),
        release_group_id=_text(group.get("id")),
    )


def _to_score(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


# --- Fingerprint -------------------------------------------------------------


@dataclass(frozen=True)
class Fingerprint:
    duration: int
    """Length of the file in seconds."""
    fingerprint: str

    def __repr__(self) -> str:
        return f"Fingerprint({self.duration} s, {len(self.fingerprint)} chars)"


def fingerprint(path: Path) -> Fingerprint | None:
    """Chromaprint fingerprint of ``path`` computed with fpcalc.

    None, with a log entry, if fpcalc is missing or cannot read the file.
    """
    try:
        command = [str(find_binary("fpcalc")), "-json", str(path)]
    except FfmpegNotFoundError as exc:
        logger.warning("No fingerprint for %s: %s", path, exc)
        return None
    try:
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_FPCALC_TIMEOUT,
            check=False,
            creationflags=CREATIONFLAGS,
        )
        if result.returncode != 0:
            raise ValueError(result.stderr.strip() or f"exit code {result.returncode}")
        data = json.loads(result.stdout)
        found = Fingerprint(
            duration=round(float(data["duration"])), fingerprint=data["fingerprint"]
        )
        if not isinstance(found.fingerprint, str) or not found.fingerprint:
            raise ValueError("empty fingerprint")
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError) as exc:
        logger.warning("No fingerprint for %s: %s", path, exc)
        return None
    return found


# --- Service -----------------------------------------------------------------


class RateLimiter:
    """Spaces calls of wait() at least ``interval`` seconds apart, across threads."""

    def __init__(
        self,
        interval: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self._interval = interval
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._next = float("-inf")

    def wait(self, cancel: threading.Event | None = None) -> None:
        """Block until the next call is allowed. Raises CancelledError."""
        with self._lock:
            now = self._clock()
            delay = self._next - now
            # Reserve the slot here, so waiting threads line up one interval apart.
            self._next = max(now, self._next) + self._interval
        self.pause(delay, cancel)

    def pause(self, seconds: float, cancel: threading.Event | None = None) -> None:
        if cancel is not None and cancel.is_set():
            raise CancelledError()
        if seconds <= 0:
            return
        if self._sleep is not None:
            self._sleep(seconds)
        elif cancel is None:
            time.sleep(seconds)
        elif cancel.wait(seconds):
            raise CancelledError()


def _file_tags(path: Path) -> Tags:
    info = probe(path)
    try:
        return read_tags(path, info.tags)
    except MetadataError as exc:
        logger.warning("Using ffprobe tags only for %s: %s", path, exc)
        return tags_from_probe(info.tags)


class LookupService:
    """Searches recordings and covers online. Thread-safe; share one instance (see
    default_service) so the rate limits hold across parallel jobs.

    ``transport``, ``clock`` and ``sleep`` replace the network and the waiting in tests.
    """

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self._client = httpx.Client(
            transport=transport,
            headers={"User-Agent": user_agent(), "Accept": "application/json"},
            timeout=REQUEST_TIMEOUT,
            # Redirects (covers, see COVER_IMAGE_DOMAIN) are followed in _send, where
            # time and size are checked; the hook runs for each of them as well.
            follow_redirects=False,
            event_hooks={"request": [_check_request]},
        )
        self._clock = clock
        self._limiters = {
            MUSICBRAINZ: RateLimiter(MUSICBRAINZ_INTERVAL, clock=clock, sleep=sleep),
            ACOUSTID: RateLimiter(ACOUSTID_INTERVAL, clock=clock, sleep=sleep),
            COVER_ART_ARCHIVE: RateLimiter(0.0, clock=clock, sleep=sleep),
        }

    def close(self) -> None:
        self._client.close()

    # --- Public -------------------------------------------------------------

    def search(
        self,
        path: Path,
        tags: Tags | None = None,
        *,
        limit: int = DEFAULT_LIMIT,
        cancel: threading.Event | None = None,
    ) -> list[Match]:
        """Recordings that fit ``path``, best first; empty if nothing was found.

        ``tags`` are the tags of the file; without them the file is read. Searches
        by fingerprint if an AcoustID key is set, and always by text. A failing
        fingerprint search is only logged.

        Raises LookupUnavailableError if MusicBrainz cannot be reached, ProbeError
        if ``tags`` is None and the file is unreadable, or CancelledError.
        """
        if tags is None:
            tags = _file_tags(path)
        found: dict[str, Match] = {}

        key = acoustid_key()
        if key is not None:
            try:
                for match in self._search_fingerprint(path, key, cancel):
                    found[match.recording_id] = match
            except LookupUnavailableError as exc:
                logger.warning("Fingerprint search for %s skipped: %s", path.name, exc)

        query = build_query(tags, path.stem)
        if query is not None:
            try:
                text_matches = self._search_text(query, limit, cancel)
            except LookupUnavailableError:
                if not found:
                    raise
                logger.warning("Text search for %s failed, fingerprint matches only", path.name)
                text_matches = []
            for match in text_matches:
                known = found.get(match.recording_id)
                if known is None or match.score > known.score:
                    found[match.recording_id] = match

        ranked = sorted(
            found.values(),
            key=lambda match: (-match.score, match.source is not MatchSource.FINGERPRINT),
        )
        return ranked[:limit]

    def fetch_cover(self, match: Match, *, cancel: threading.Event | None = None) -> Cover | None:
        """Front cover of ``match`` from the Cover Art Archive (COVER_SIZE pixels),
        or None if it has none.

        Raises LookupUnavailableError or CancelledError.
        """
        candidates = [("release", match.release_id), ("release-group", match.release_group_id)]
        for kind, mbid in candidates:
            if mbid is None or not _MBID_PATTERN.fullmatch(mbid):
                continue
            response = self._request(
                COVER_ART_ARCHIVE,
                "GET",
                f"{COVER_ART_URL}/{kind}/{mbid}/front-{COVER_SIZE}",
                cancel,
                allow_missing=True,
                max_bytes=MAX_COVER_BYTES,
            )
            if response is None:
                continue
            data = response.content
            mime = sniff_mime(data)
            if mime is None or len(data) > MAX_COVER_BYTES:
                logger.warning("Unusable cover for %s %s (%d bytes)", kind, mbid, len(data))
                continue
            return Cover(data, mime)
        return None

    # --- Searches -----------------------------------------------------------

    def _search_text(
        self, query: TextQuery, limit: int, cancel: threading.Event | None
    ) -> list[Match]:
        matches = []
        for recording in self._musicbrainz(query.lucene, limit, cancel):
            match = _parse_recording(recording, 0, MatchSource.TEXT)
            if match is None:
                continue
            similarity = _similarity(query, match.artist, match.title)
            score = round(_to_score(recording.get("score")) * similarity)
            matches.append(replace(match, score=max(0, min(score, 100))))
        return matches

    def _search_fingerprint(
        self, path: Path, key: str, cancel: threading.Event | None
    ) -> list[Match]:
        print_ = fingerprint(path)
        if print_ is None:
            return []
        response = self._request(
            ACOUSTID,
            "POST",
            ACOUSTID_URL,
            cancel,
            # In the body, not the URL: URLs end up in logs and error messages.
            data={
                "client": key,
                "format": "json",
                "meta": "recordingids",
                "duration": str(print_.duration),
                "fingerprint": print_.fingerprint,
            },
        )
        assert response is not None
        data = self._json(ACOUSTID, response)
        if data.get("status") != "ok":
            error = data.get("error")
            code = error.get("code") if isinstance(error, dict) else None
            # Only the code: the server's message could repeat what was sent.
            logger.warning("AcoustID rejected the request (error code %s)", code)
            raise LookupUnavailableError(ACOUSTID)

        scores: dict[str, int] = {}
        for result in data.get("results") or []:
            if not isinstance(result, dict):
                continue
            score = round(_to_fraction(result.get("score")) * 100)
            for recording in result.get("recordings") or []:
                mbid = recording.get("id") if isinstance(recording, dict) else None
                if isinstance(mbid, str) and _MBID_PATTERN.fullmatch(mbid):
                    scores[mbid] = max(score, scores.get(mbid, 0))
        best = sorted(scores, key=lambda mbid: -scores[mbid])[:_MAX_FINGERPRINT_RECORDINGS]
        if not best:
            return []

        matches = []
        for recording in self._musicbrainz(f"rid:({' OR '.join(best)})", len(best), cancel):
            mbid = str(recording.get("id"))
            if mbid not in scores:
                continue
            match = _parse_recording(recording, scores[mbid], MatchSource.FINGERPRINT)
            if match is not None:
                matches.append(match)
        return matches

    def _musicbrainz(
        self, lucene: str, limit: int, cancel: threading.Event | None
    ) -> list[dict[str, Any]]:
        response = self._request(
            MUSICBRAINZ,
            "GET",
            MUSICBRAINZ_URL,
            cancel,
            params={"query": lucene, "fmt": "json", "limit": str(limit)},
        )
        assert response is not None
        recordings = self._json(MUSICBRAINZ, response).get("recordings") or []
        if not isinstance(recordings, list):
            raise LookupUnavailableError(MUSICBRAINZ)
        return [recording for recording in recordings if isinstance(recording, dict)]

    # --- HTTP ---------------------------------------------------------------

    def _request(
        self,
        service: str,
        method: str,
        url: str,
        cancel: threading.Event | None,
        *,
        params: Mapping[str, str] | None = None,
        data: Mapping[str, str] | None = None,
        allow_missing: bool = False,
        max_bytes: int = MAX_JSON_BYTES,
    ) -> httpx.Response | None:
        """One request, repeated once if the service asks to slow down.

        None for HTTP 404 with ``allow_missing``. Raises LookupUnavailableError for
        network errors, every other unexpected status and an answer that takes longer
        than RESPONSE_DEADLINE or is larger than ``max_bytes``, or CancelledError.

        Once ``cancel`` is set, no further request starts, not even a redirect, and the
        answer on its way is dropped after its next block of data.
        """
        limiter = self._limiters[service]
        extensions = {_CANCEL_EXTENSION: cancel} if cancel is not None else {}
        for attempt in (1, 2):
            limiter.wait(cancel)
            try:
                request = self._client.build_request(
                    method, url, params=params, data=data, extensions=extensions
                )
                response = self._send(service, request, cancel, max_bytes)
            except (httpx.HTTPError, httpx.InvalidURL) as exc:
                if cancel is not None and cancel.is_set():
                    raise CancelledError() from exc
                # Type and message only; request bodies are never logged.
                logger.warning("%s request failed: %s: %s", service, type(exc).__name__, exc)
                raise LookupUnavailableError(service) from exc
            if cancel is not None and cancel.is_set():
                raise CancelledError()
            status = response.status_code
            if status == httpx.codes.OK:
                return response
            if status == httpx.codes.NOT_FOUND and allow_missing:
                return None
            if status in (httpx.codes.TOO_MANY_REQUESTS, httpx.codes.SERVICE_UNAVAILABLE):
                if attempt == 1:
                    delay = _retry_delay(response.headers.get("Retry-After"))
                    logger.info("%s asks to slow down, retrying in %.1f s", service, delay)
                    limiter.pause(delay, cancel)
                    continue
            elif service == ACOUSTID and status == httpx.codes.BAD_REQUEST:
                # AcoustID reports errors such as an invalid key as JSON with status 400.
                return response
            logger.warning("%s answered with HTTP %d", service, status)
            raise LookupUnavailableError(service)
        raise AssertionError("unreachable")

    def _send(
        self,
        service: str,
        request: httpx.Request,
        cancel: threading.Event | None,
        max_bytes: int,
    ) -> httpx.Response:
        """Send ``request``, follow its redirects and read the answer in blocks.

        Returns the final answer, fully read. A redirect is only followed where
        REDIRECT_TARGETS allows it for ``service`` (none for AcoustID), else
        RedirectNotAllowedError; on a change of host it carries no body and no
        confidential headers. Raises ResponseLimitError once RESPONSE_DEADLINE has
        passed (checked before each request and after each block) or the answer grows
        beyond ``max_bytes``, CancelledError once ``cancel`` is set (the event hook
        checks it before each request, this loop after each block), or another httpx
        error.
        """
        deadline = self._clock() + RESPONSE_DEADLINE
        for _redirect in range(_MAX_REDIRECTS + 1):
            if self._clock() > deadline:
                raise ResponseLimitError(_too_slow(), request=request)
            response = self._client.send(request, stream=True)
            try:
                redirect = response.next_request
                if redirect is None:
                    return _read(response, cancel, max_bytes, deadline, self._clock)
                # The body of a redirect is not read.
                if not redirect_allowed(service, redirect.url):
                    raise RedirectNotAllowedError(
                        f"{service} may not redirect to {redirect.url.scheme}://"
                        f"{redirect.url.host}",
                        request=request,
                    )
                request = _without_secrets(redirect, request)
            finally:
                response.close()
        raise httpx.TooManyRedirects("too many redirects", request=request)

    @staticmethod
    def _json(service: str, response: httpx.Response) -> dict[str, Any]:
        try:
            data = response.json()
        except ValueError as exc:
            logger.warning("%s sent no valid JSON", service)
            raise LookupUnavailableError(service) from exc
        if not isinstance(data, dict):
            logger.warning("%s sent unexpected JSON", service)
            raise LookupUnavailableError(service)
        return data


def _too_slow() -> str:
    return f"answer took longer than {RESPONSE_DEADLINE:g} s"


def _read(
    response: httpx.Response,
    cancel: threading.Event | None,
    max_bytes: int,
    deadline: float,
    clock: Callable[[], float],
) -> httpx.Response:
    """Read a streamed answer block by block and return it as a complete response.

    After each block: cancelled → CancelledError at once; more than ``max_bytes``
    (decoded) or past ``deadline`` → ResponseLimitError. An announced Content-Length
    above ``max_bytes`` is refused before anything is read.
    """
    request = response.request
    announced = response.headers.get("Content-Length", "")
    if announced.isdigit() and int(announced) > max_bytes:
        raise ResponseLimitError(f"answer larger than {max_bytes} bytes", request=request)
    blocks: list[bytes] = []
    size = 0
    for block in response.iter_bytes():
        if cancel is not None and cancel.is_set():
            raise CancelledError()
        size += len(block)
        if size > max_bytes:
            raise ResponseLimitError(f"answer larger than {max_bytes} bytes", request=request)
        if clock() > deadline:
            raise ResponseLimitError(_too_slow(), request=request)
        blocks.append(block)
    # The content is decoded already; headers that describe the encoding would not fit.
    headers = [
        (name, value)
        for name, value in response.headers.multi_items()
        if name.lower() not in _UNENCODED_HEADERS
    ]
    return httpx.Response(
        response.status_code, headers=headers, content=b"".join(blocks), request=request
    )


def _to_fraction(value: Any) -> float:
    try:
        return max(0.0, min(float(value), 1.0))
    except (TypeError, ValueError):
        return 0.0


def _retry_delay(retry_after: str | None) -> float:
    try:
        seconds = float(retry_after) if retry_after is not None else MUSICBRAINZ_INTERVAL
    except ValueError:
        seconds = MUSICBRAINZ_INTERVAL
    return max(0.0, min(seconds, _MAX_RETRY_DELAY))


_default_service: LookupService | None = None
_default_lock = threading.Lock()


def default_service() -> LookupService:
    """The shared service of this process (one rate limit for all callers)."""
    global _default_service
    with _default_lock:
        if _default_service is None:
            _default_service = LookupService()
        return _default_service
