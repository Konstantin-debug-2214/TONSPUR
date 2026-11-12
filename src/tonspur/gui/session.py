"""Connects the GUI to tonspur.core: the job queue and the metadata of each file.

Everything slow runs in worker threads (the queue's own and a small pool for tags,
covers and the online search). Their results arrive as Qt signals, which Qt
delivers in the GUI thread; only there is the state in this module touched.
"""

import logging
import tempfile
import threading
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot

from tonspur.core import lookup
from tonspur.core.cover import PNG, Cover, load_image, read_cover
from tonspur.core.errors import CancelledError, LookupUnavailableError, MetadataError, TonspurError
from tonspur.core.formats import DEFAULT_QUALITY, FORMATS, AudioFormat
from tonspur.core.jobs import (
    ExportSettings,
    JobQueue,
    JobSnapshot,
    JobState,
    QueueStatus,
    expand_sources,
)
from tonspur.core.metadata import Tags, read_tags, tags_from_probe
from tonspur.core.probe import ProbeResult

logger = logging.getLogger(__name__)

_METADATA_WORKERS = 2


class LookupState(Enum):
    WAITING = "waiting"
    """The file is still being analysed."""
    SEARCHING = "searching"
    FOUND = "found"
    NOT_FOUND = "not_found"
    UNAVAILABLE = "unavailable"


class CoverOrigin(Enum):
    SOURCE = "Quelldatei"
    ONLINE = "MusicBrainz"
    OWN = "Eigenes Bild"


@dataclass(frozen=True)
class ExportOptions:
    """Settings of the export tab; they apply to every file of the queue."""

    format: AudioFormat = AudioFormat.MP3
    quality: int = DEFAULT_QUALITY
    """kbit/s; ignored for lossless formats."""
    normalize: bool = False
    tempo: float = 1.0

    @property
    def lossless(self) -> bool:
        return FORMATS[self.format].lossless


@dataclass
class FileMetadata:
    """Tags and cover of one file as shown in the tab "Metadaten & Cover"."""

    tags: Tags = Tags()
    loaded: bool = False
    """False until the tags of the source have been read."""
    cover: Cover | None = None
    cover_origin: CoverOrigin | None = None
    lookup: LookupState = LookupState.WAITING
    edited: bool = False
    """The user changed a field; an automatic search no longer overwrites the tags."""
    search_id: int = 0
    cancel: threading.Event = field(default_factory=threading.Event)


@dataclass(frozen=True)
class _SourceResult:
    tags: Tags
    cover: Cover | None


@dataclass(frozen=True)
class _SearchResult:
    state: LookupState
    tags: Tags = Tags()
    cover: Cover | None = None


class Session(QObject):
    """The queue and the per-file metadata behind the main window."""

    jobChanged = Signal(object)  # noqa: N815 (JobSnapshot)
    statusChanged = Signal(object)  # noqa: N815 (QueueStatus)
    metadataChanged = Signal(int)  # noqa: N815 (job id)

    # Results of worker threads, delivered in the GUI thread.
    _sourceLoaded = Signal(int, int, object)  # noqa: N815
    _searchFinished = Signal(int, int, object)  # noqa: N815

    def __init__(self, *, max_workers: int | None = None, auto_lookup: bool = True) -> None:
        super().__init__()
        self.auto_lookup = auto_lookup
        self.options = ExportOptions()
        self._metadata: dict[int, FileMetadata] = {}
        self._snapshots: dict[int, JobSnapshot] = {}
        self._pool = ThreadPoolExecutor(_METADATA_WORKERS, "tonspur-metadata")
        self._temp = tempfile.TemporaryDirectory(prefix="tonspur-gui-")
        self._closed = False
        self._sourceLoaded.connect(self._on_source_loaded)
        self._searchFinished.connect(self._on_search_finished)
        self._queueJob.connect(self._on_job)
        self._queueStatus.connect(self.statusChanged)
        # The queue calls back from its worker threads; emitting a signal hands over.
        self._queue = JobQueue(
            max_workers=max_workers,
            on_job_update=self._queueJob.emit,
            on_status=self._queueStatus.emit,
        )

    _queueJob = Signal(object)  # noqa: N815
    _queueStatus = Signal(object)  # noqa: N815

    # --- Queries ------------------------------------------------------------

    def jobs(self) -> list[JobSnapshot]:
        return self._queue.jobs()

    def job(self, job_id: int) -> JobSnapshot:
        return self._queue.job(job_id)

    def status(self) -> QueueStatus:
        return self._queue.status()

    def metadata(self, job_id: int) -> FileMetadata:
        return self._metadata[job_id]

    def pending_count(self) -> int:
        """Number of files the main button would convert."""
        return sum(_convertible(job) for job in self._queue.jobs())

    def is_converting(self) -> bool:
        return any(job.state in (JobState.QUEUED, JobState.RUNNING) for job in self._queue.jobs())

    # --- Commands -----------------------------------------------------------

    def add(self, paths: Iterable[Path]) -> list[int]:
        """Add files or folders to the queue; they are analysed in the background."""
        sources = expand_sources(paths)
        if not sources:
            return []
        # Registered before the queue can report on the new jobs.
        first = max(self._metadata, default=0) + 1
        for job_id in range(first, first + len(sources)):
            self._metadata[job_id] = FileMetadata()
        ids = self._queue.add(sources, self._settings_for(None))
        assert ids == list(range(first, first + len(sources)))
        return ids

    def set_options(self, options: ExportOptions) -> None:
        self.options = options

    def edit_tags(self, job_id: int, tags: Tags) -> None:
        """Take over what the user typed into the fields."""
        entry = self._metadata[job_id]
        if tags != entry.tags:
            entry.tags = tags
            entry.edited = True

    def set_own_cover(self, job_id: int, image: Path) -> None:
        """Use an own picture as cover. Raises SettingsError if it is unusable."""
        entry = self._metadata[job_id]
        entry.cover = load_image(image)
        entry.cover_origin = CoverOrigin.OWN
        self.metadataChanged.emit(job_id)

    def search_again(self, job_id: int) -> None:
        """Search online for the file once more; a match replaces tags and cover."""
        job = self._queue.job(job_id)
        entry = self._metadata[job_id]
        if job.info is None or not entry.loaded:
            return
        entry.edited = False
        self._start_search(job_id, job.source, entry)

    def convert(self) -> int:
        """Convert every file that is not done yet with the current settings.

        Returns how many were started. Raises SettingsError for invalid settings.
        """
        for job in self._queue.jobs():
            if _convertible(job):
                self._queue.set_settings(job.id, self._settings_for(job.id))
        return self._queue.start()

    def cancel(self) -> None:
        self._queue.cancel_all()

    def close(self) -> None:
        """Cancel everything and release the worker threads."""
        if self._closed:
            return
        self._closed = True
        for entry in self._metadata.values():
            entry.cancel.set()
        self._pool.shutdown(wait=False, cancel_futures=True)
        self._queue.close()
        self._temp.cleanup()

    # --- Settings -----------------------------------------------------------

    def _settings_for(self, job_id: int | None) -> ExportSettings:
        options = self.options
        settings = ExportSettings(
            format=options.format,
            quality=None if options.lossless else options.quality,
            normalize=options.normalize,
            tempo=options.tempo,
        )
        entry = self._metadata.get(job_id) if job_id is not None else None
        if entry is None or not entry.loaded:
            return settings
        # Every field is given, so an emptied field is removed from the file.
        tags = Tags(
            *(getattr(entry.tags, name) or "" for name in ("artist", "title", "album", "year"))
        )
        if entry.cover is None:
            return replace(settings, tags=tags, source_cover=False)
        if entry.cover_origin is CoverOrigin.SOURCE:
            return replace(settings, tags=tags)
        suffix = ".png" if entry.cover.mime == PNG else ".jpg"
        image = Path(self._temp.name) / f"cover-{job_id}{suffix}"
        image.write_bytes(entry.cover.data)
        return replace(settings, tags=tags, cover_image=image)

    # --- Queue callbacks (GUI thread) ---------------------------------------

    @Slot(object)
    def _on_job(self, job: JobSnapshot) -> None:
        if self._closed:
            return
        previous = self._snapshots.get(job.id)
        self._snapshots[job.id] = job
        entry = self._metadata.get(job.id)
        analysed = job.info is not None and (previous is None or previous.info is None)
        if entry is not None and analysed and not entry.loaded and job.info is not None:
            self._pool.submit(self._load_source, job.id, job.source, job.info, entry)
        self.jobChanged.emit(job)

    # --- Workers ------------------------------------------------------------

    def _load_source(
        self, job_id: int, source: Path, info: ProbeResult, entry: FileMetadata
    ) -> None:
        """Worker thread: tags and cover of the source, then the online search."""
        try:
            try:
                tags = read_tags(source, info.tags)
            except MetadataError as exc:
                logger.warning("Using ffprobe tags only for %s: %s", source, exc)
                tags = tags_from_probe(info.tags)
            cover = read_cover(source, info, cancel=entry.cancel)
        except CancelledError:
            return
        except Exception:
            logger.exception("Reading the metadata of %s failed", source)
            tags, cover = tags_from_probe(info.tags), None
        self._sourceLoaded.emit(job_id, entry.search_id, _SourceResult(tags, cover))

    def _search(
        self, job_id: int, search_id: int, source: Path, tags: Tags, entry: FileMetadata
    ) -> None:
        """Worker thread: online search for one file."""
        service = lookup.default_service()
        try:
            matches = service.search(source, tags, cancel=entry.cancel)
            if not matches or matches[0].score < lookup.AUTO_APPLY_SCORE:
                result = _SearchResult(LookupState.NOT_FOUND)
            else:
                best = matches[0]
                try:
                    cover = service.fetch_cover(best, cancel=entry.cancel)
                except LookupUnavailableError as exc:
                    logger.warning("Online cover for %s failed: %s", source, exc)
                    cover = None
                result = _SearchResult(LookupState.FOUND, best.tags, cover)
        except CancelledError:
            return
        except LookupUnavailableError as exc:
            logger.warning("Online lookup for %s failed: %s", source, exc)
            result = _SearchResult(LookupState.UNAVAILABLE)
        except TonspurError as exc:
            logger.warning("Online lookup for %s failed: %s", source, exc)
            result = _SearchResult(LookupState.NOT_FOUND)
        except Exception:
            logger.exception("Online lookup for %s failed", source)
            result = _SearchResult(LookupState.UNAVAILABLE)
        self._searchFinished.emit(job_id, search_id, result)

    def _start_search(self, job_id: int, source: Path, entry: FileMetadata) -> None:
        entry.search_id += 1
        entry.lookup = LookupState.SEARCHING
        self._pool.submit(self._search, job_id, entry.search_id, source, entry.tags, entry)
        self.metadataChanged.emit(job_id)

    # --- Worker results (GUI thread) ----------------------------------------

    @Slot(int, int, object)
    def _on_source_loaded(self, job_id: int, search_id: int, result: _SourceResult) -> None:
        entry = self._metadata.get(job_id)
        if self._closed or entry is None or entry.loaded:
            return
        entry.loaded = True
        if not entry.edited:
            entry.tags = result.tags
        if entry.cover is None and result.cover is not None:
            entry.cover, entry.cover_origin = result.cover, CoverOrigin.SOURCE
        if self.auto_lookup:
            self._start_search(job_id, self._queue.job(job_id).source, entry)
        else:
            entry.lookup = LookupState.NOT_FOUND
            self.metadataChanged.emit(job_id)

    @Slot(int, int, object)
    def _on_search_finished(self, job_id: int, search_id: int, result: _SearchResult) -> None:
        entry = self._metadata.get(job_id)
        if self._closed or entry is None or search_id != entry.search_id:
            return  # outdated: a newer search is running
        entry.lookup = result.state
        if result.state is LookupState.FOUND:
            if not entry.edited:
                entry.tags = entry.tags.merged(result.tags)
            if result.cover is not None and entry.cover_origin is not CoverOrigin.OWN:
                entry.cover, entry.cover_origin = result.cover, CoverOrigin.ONLINE
        self.metadataChanged.emit(job_id)


def _convertible(job: JobSnapshot) -> bool:
    """True if JobQueue.start() would convert the job."""
    return (
        job.info is not None
        and job.info.audio is not None
        and job.state in (JobState.READY, JobState.CANCELLED, JobState.FAILED)
    )
