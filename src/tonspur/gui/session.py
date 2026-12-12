"""Connects the GUI to tonspur.core: the job queue and, for each file, its metadata,
its trim, its waveform and the preview.

Everything slow runs in worker threads (the queue's own and small pools for tags,
covers and the online search, for waveforms and for the preview). Their results
arrive as Qt signals, which Qt delivers in the GUI thread; only there is the state
in this module touched.
"""

import contextlib
import logging
import tempfile
import threading
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot

from tonspur.core import lookup, waveform
from tonspur.core.cover import PNG, Cover, load_image, read_cover
from tonspur.core.errors import CancelledError, LookupUnavailableError, MetadataError, TonspurError
from tonspur.core.formats import DEFAULT_QUALITY, FORMATS, AudioFormat
from tonspur.core.i18n import N_, _
from tonspur.core.jobs import (
    ExportSettings,
    JobQueue,
    JobSnapshot,
    JobState,
    QueueStatus,
    expand_sources,
)
from tonspur.core.metadata import Tags, read_tags, tags_from_probe
from tonspur.core.preview import Preview, render_preview
from tonspur.core.probe import ProbeResult
from tonspur.core.waveform import Waveform

logger = logging.getLogger(__name__)

_METADATA_WORKERS = 2
_WAVEFORM_WORKERS = 2

Trim = tuple[float | None, float | None]
"""Start and end of the part to keep, in seconds of the source; None = not trimmed."""


class LookupState(Enum):
    WAITING = "waiting"
    """The file is still being analysed."""
    SEARCHING = "searching"
    FOUND = "found"
    NOT_FOUND = "not_found"
    UNAVAILABLE = "unavailable"
    OFF = "off"
    """Not searched because the online search is switched off."""


class CoverOrigin(Enum):
    """Where the cover comes from; the value is shown (translated with _)."""

    SOURCE = N_("Quelldatei")
    ONLINE = "MusicBrainz"
    OWN = N_("Eigenes Bild")


@dataclass(frozen=True)
class ExportOptions:
    """Settings of the export tab; every row of the queue has its own."""

    format: AudioFormat = AudioFormat.MP3
    quality: int = DEFAULT_QUALITY
    """kbit/s; ignored for lossless formats."""
    normalize: bool = False
    tempo: float = 1.0
    remove_vocals: bool = False
    """Cancel the centre channel; files that are not stereo are left as they are."""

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
    search_cancel: threading.Event = field(default_factory=threading.Event)
    """Stops the running online search; a new search gets a new one."""


@dataclass(frozen=True)
class _PreviewKey:
    """Everything a rendered preview depends on."""

    job_id: int
    start: float | None
    end: float | None
    tempo: float
    normalize: bool
    remove_vocals: bool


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
    waveformChanged = Signal(int)  # noqa: N815 (job id)
    previewReady = Signal(int, object)  # noqa: N815 (request, Preview)
    previewFailed = Signal(int, str)  # noqa: N815 (request, message)

    # Results of worker threads, delivered in the GUI thread.
    _sourceLoaded = Signal(int, int, object)  # noqa: N815
    _searchFinished = Signal(int, int, object)  # noqa: N815
    _waveformLoaded = Signal(int, object)  # noqa: N815 (job id, Waveform or None)
    _previewRendered = Signal(int, object, object)  # noqa: N815 (request, key, result)

    def __init__(self, *, max_workers: int | None = None, online_search: bool = False) -> None:
        super().__init__()
        self._online_search = online_search
        self.options = ExportOptions()
        """The export settings used last; new files start with them."""
        self._options: dict[int, ExportOptions] = {}
        self._next_id = 1  # runs along with the ids of the queue
        self.out_dir: Path | None = None
        """Folder for the converted files; None = next to each source file."""
        self._metadata: dict[int, FileMetadata] = {}
        self._snapshots: dict[int, JobSnapshot] = {}
        self._pool = ThreadPoolExecutor(_METADATA_WORKERS, "tonspur-metadata")
        self._trims: dict[int, Trim] = {}
        self._parents: dict[int, int] = {}  # clip -> the job of its original
        self._outputs: dict[int, list[Path]] = {}  # the files a row has written, oldest first
        self._waveforms: dict[int, Waveform | None] = {}  # None = could not be computed
        self._waveform_pool = ThreadPoolExecutor(_WAVEFORM_WORKERS, "tonspur-waveform")
        self._preview_pool = ThreadPoolExecutor(1, "tonspur-preview")
        self._preview: tuple[_PreviewKey, Preview] | None = None
        self._preview_request = 0
        self._preview_cancel = threading.Event()
        self._cancel = threading.Event()  # set when the session closes
        self._temp = tempfile.TemporaryDirectory(prefix="tonspur-gui-", ignore_cleanup_errors=True)
        self._closed = False
        self._waveformLoaded.connect(self._on_waveform_loaded)
        self._previewRendered.connect(self._on_preview_rendered)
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

    def options_for(self, job_id: int) -> ExportOptions:
        """The export settings of one row."""
        return self._options.get(job_id, self.options)

    def outputs(self, job_id: int) -> list[Path]:
        """The files this row has written so far, oldest first. They are remembered
        also when the row waits to be converted again."""
        return list(self._outputs.get(job_id, ()))

    def last_output(self, job_id: int) -> Path | None:
        """The file this row has written last and that still exists."""
        return next((path for path in reversed(self.outputs(job_id)) if path.exists()), None)

    def clips_of(self, job_id: int) -> list[int]:
        return [clip for clip, origin in self._parents.items() if origin == job_id]

    def trim(self, job_id: int) -> Trim:
        return self._trims.get(job_id, (None, None))

    def is_clip(self, job_id: int) -> bool:
        return job_id in self._parents

    def can_clip(self, job_id: int) -> bool:
        """True for an original whose markers do not span the whole file."""
        return job_id not in self._parents and self.trim(job_id) != (None, None)

    def waveform(self, job_id: int) -> Waveform | None:
        """The waveform of a file once it has been computed; a clip shows that of
        its original."""
        return self._waveforms.get(self._parents.get(job_id, job_id))

    def waveform_failed(self, job_id: int) -> bool:
        job_id = self._parents.get(job_id, job_id)
        return job_id in self._waveforms and self._waveforms[job_id] is None

    def cached_preview(self, job_id: int) -> Preview | None:
        """The rendered preview of a file, if it still fits its current settings."""
        if self._preview is not None and self._preview[0] == self._preview_key(job_id):
            return self._preview[1]
        return None

    @property
    def online_search(self) -> bool:
        """Whether files are looked up online (MusicBrainz, AcoustID, Cover Art Archive).
        Off, the session opens no network connection at all."""
        return self._online_search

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
        first = self._next_id
        self._next_id += len(sources)
        for job_id in range(first, first + len(sources)):
            self._metadata[job_id] = FileMetadata()
            self._options[job_id] = self.options
        ids = self._queue.add(sources, self._settings_for(None))
        assert ids == list(range(first, first + len(sources)))
        return ids

    def add_clip(self, job_id: int) -> int:
        """Turn the part between the markers of an original into a job of its own,
        listed below it, and put the markers of the original back to the whole file.

        The clip starts with the tags and the cover of the original as they are now;
        its export settings are those of the original, not the ones used last.
        Afterwards it is a file like any other: its markers, tags, cover and settings
        can be changed, and it can be listened to. Returns its id. Raises ValueError if
        ``job_id`` cannot be cut (can_clip).
        """
        if not self.can_clip(job_id):
            raise ValueError("nothing to cut: the markers span the whole file")
        clip_id = self._next_id
        origin = self._metadata[job_id]
        entry = FileMetadata()
        if origin.loaded:
            _inherit(entry, origin)
        # else: filled as soon as the original has been read (_on_source_loaded)
        self._metadata[clip_id] = entry
        self._options[clip_id] = self.options_for(job_id)
        self._parents[clip_id] = job_id
        self._trims[clip_id] = self._trims.pop(job_id)
        try:
            new_id = self._queue.add_clip(job_id, self._settings_for(clip_id))
        except BaseException:
            self._trims[job_id] = self._trims.pop(clip_id)
            del self._parents[clip_id], self._metadata[clip_id], self._options[clip_id]
            raise
        assert new_id == clip_id
        self._next_id += 1
        self._queue.reopen(job_id)  # the original is whole again
        return clip_id

    def set_options(self, options: ExportOptions) -> None:
        """Set the export settings that new files start with."""
        self.options = options

    def set_job_options(self, job_id: int, options: ExportOptions) -> None:
        """Change the export settings of one row; they also become the ones used last.
        A row that is done can be converted again."""
        self.options = options
        if options != self._options.get(job_id):
            self._options[job_id] = options
            self._queue.reopen(job_id)

    def apply_to_all(self, options: ExportOptions) -> None:
        """Give every row these export settings."""
        self.options = options
        for job_id in self._metadata:
            self.set_job_options(job_id, options)

    def remove(self, job_id: int) -> list[int]:
        """Take a row out of the queue; an original takes its clips along. A running
        conversion of them is cancelled. No file is deleted. Returns the removed ids."""
        ids = self._queue.remove(job_id)
        for removed in ids:
            entry = self._metadata.pop(removed)
            entry.cancel.set()
            entry.search_cancel.set()
            for store in (
                self._options, self._trims, self._parents, self._waveforms, self._snapshots,
                self._outputs,
            ):  # fmt: skip
                store.pop(removed, None)
        return ids

    def remove_done(self) -> list[int]:
        """Remove every finished row. An original with clips that are not finished
        stays, because they would go with it."""
        removed: list[int] = []
        for job in self._queue.jobs():
            if job.id in removed or job.state is not JobState.DONE:
                continue
            clips = [self._queue.job(clip) for clip in self.clips_of(job.id)]
            if all(clip.state is JobState.DONE for clip in clips):
                removed += self.remove(job.id)
        return removed

    def clear(self) -> list[int]:
        """Remove every row, clips included; running conversions are cancelled (``remove``).
        No file is deleted. Returns the removed ids."""
        removed: list[int] = []
        for job in self._queue.jobs():
            if job.id not in removed:
                removed += self.remove(job.id)
        return removed

    def forget_output(self, job_id: int, output: Path) -> None:
        """A file of this row is gone. If it was the result of the finished row, the
        row can be converted again."""
        files = self._outputs.get(job_id, [])
        if output in files:
            files.remove(output)
        if self._queue.job(job_id).output == output:
            self._queue.reopen(job_id)

    def set_out_dir(self, out_dir: Path | None) -> None:
        """Where the next conversions write to; None = next to each source file."""
        self.out_dir = out_dir

    def edit_tags(self, job_id: int, tags: Tags) -> None:
        """Take over what the user typed into the fields."""
        entry = self._metadata[job_id]
        if tags != entry.tags:
            entry.tags = tags
            entry.edited = True

    def set_trim(self, job_id: int, start: float | None, end: float | None) -> None:
        """Keep only the part between ``start`` and ``end`` (seconds of the source) of
        this file, in the preview and in the export. None = from the beginning or to
        the end."""
        trim = (start or None, end)
        if trim != self.trim(job_id):
            self._trims[job_id] = trim
            self._queue.reopen(job_id)  # a finished row can be converted again

    def request_preview(self, job_id: int) -> int:
        """Render the preview of a file with its current settings in the background.

        Returns the number of the request; previewReady or previewFailed carry it. A
        request that is still running is cancelled.
        """
        self.cancel_preview()
        job = self._queue.job(job_id)
        key = self._preview_key(job_id)
        self._preview_request += 1
        request = self._preview_request
        self._preview_cancel = threading.Event()
        target = Path(self._temp.name) / f"preview-{request}.pcm"
        self._preview_pool.submit(
            self._render_preview, request, key, job, target, self._preview_cancel
        )
        return request

    def cancel_preview(self) -> None:
        """Give up the preview that is being rendered, if any."""
        self._preview_cancel.set()
        self._preview_request += 1  # whatever still arrives is outdated

    def set_own_cover(self, job_id: int, image: Path) -> None:
        """Use an own picture as cover. Raises SettingsError if it is unusable."""
        entry = self._metadata[job_id]
        entry.cover = load_image(image)
        entry.cover_origin = CoverOrigin.OWN
        self.metadataChanged.emit(job_id)

    def set_online_search(self, on: bool) -> None:
        """Switch the online search on or off.

        Off, running searches stop before their next request, no file is searched
        after it has been added, and search_again does nothing. Switched on again, the
        files that were not searched because of it are searched now.
        """
        if on == self._online_search:
            return
        self._online_search = on
        for job_id, entry in list(self._metadata.items()):
            if not on:
                if entry.lookup is LookupState.SEARCHING:
                    entry.search_cancel.set()
                    entry.search_id += 1  # whatever still arrives is outdated
                    entry.lookup = LookupState.OFF
                    self.metadataChanged.emit(job_id)
            elif entry.lookup is LookupState.OFF and job_id not in self._parents:
                self._start_search(job_id, self._queue.job(job_id).source, entry)

    def search_again(self, job_id: int) -> None:
        """Search online for the file once more; a match replaces tags and cover.
        Does nothing while the online search is switched off."""
        job = self._queue.job(job_id)
        entry = self._metadata[job_id]
        if not self._online_search or job.info is None or not entry.loaded:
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
            entry.search_cancel.set()
        self._cancel.set()
        self._preview_cancel.set()
        self._pool.shutdown(wait=False, cancel_futures=True)
        self._waveform_pool.shutdown(wait=True, cancel_futures=True)
        self._preview_pool.shutdown(wait=True, cancel_futures=True)
        self._queue.close()
        self._temp.cleanup()

    # --- Settings -----------------------------------------------------------

    def _settings_for(self, job_id: int | None) -> ExportSettings:
        options = self.options_for(job_id) if job_id is not None else self.options
        start, end = self.trim(job_id) if job_id is not None else (None, None)
        settings = ExportSettings(
            format=options.format,
            quality=None if options.lossless else options.quality,
            out_dir=self.out_dir,
            start=start,
            end=end,
            normalize=options.normalize,
            tempo=options.tempo,
            remove_vocals=options.remove_vocals,
            clip=job_id in self._parents,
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

    def _preview_key(self, job_id: int) -> _PreviewKey:
        start, end = self.trim(job_id)
        options = self.options_for(job_id)
        return _PreviewKey(
            job_id, start, end, options.tempo, options.normalize, options.remove_vocals
        )

    # --- Queue callbacks (GUI thread) ---------------------------------------

    @Slot(object)
    def _on_job(self, job: JobSnapshot) -> None:
        if self._closed or job.id not in self._metadata:
            return  # also: a late report about a row that has been removed
        previous = self._snapshots.get(job.id)
        self._snapshots[job.id] = job
        if job.state is JobState.DONE and job.output is not None:
            files = self._outputs.setdefault(job.id, [])
            if job.output not in files:
                files.append(job.output)
        entry = self._metadata.get(job.id)
        # A clip is not analysed: tags, cover and waveform come from its original.
        analysed = (
            job.parent is None
            and job.info is not None
            and (previous is None or previous.info is None)
        )
        if entry is not None and analysed and not entry.loaded and job.info is not None:
            self._pool.submit(self._load_source, job.id, job.source, job.info, entry)
        if analysed and job.info is not None and job.info.audio is not None:
            self._waveform_pool.submit(self._load_waveform, job.id, job.source, job.info)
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

    def _load_waveform(self, job_id: int, source: Path, info: ProbeResult) -> None:
        """Worker thread: the peaks of one file, from the cache if it was seen before."""
        result: Waveform | None = None
        try:
            result = waveform.default_cache().load(source, info=info, cancel=self._cancel)
        except CancelledError:
            return
        except TonspurError as exc:
            logger.warning("No waveform for %s: %s", source, exc)
        except Exception:
            logger.exception("Computing the waveform of %s failed", source)
        self._waveformLoaded.emit(job_id, result)

    def _render_preview(
        self,
        request: int,
        key: _PreviewKey,
        job: JobSnapshot,
        target: Path,
        cancel: threading.Event,
    ) -> None:
        """Worker thread: the preview of one file as PCM in the temporary folder."""
        result: Preview | str
        try:
            result = render_preview(
                job.source,
                target,
                start=key.start,
                end=key.end,
                tempo=key.tempo,
                normalize=key.normalize,
                remove_vocals=key.remove_vocals,
                cancel=cancel,
                info=job.info,
            )
        except CancelledError:
            return
        except TonspurError as exc:
            result = str(exc)
        except Exception as exc:
            logger.exception("Rendering the preview of %s failed", job.source)
            result = _("Unerwarteter Fehler bei {name}: {error}").format(
                name=job.source.name, error=exc
            )
        self._previewRendered.emit(request, key, result)

    def _search(
        self, job_id: int, search_id: int, source: Path, tags: Tags, cancel: threading.Event
    ) -> None:
        """Worker thread: online search for one file. ``cancel`` stops it."""
        if cancel.is_set():
            return
        service = lookup.default_service()
        try:
            matches = service.search(source, tags, cancel=cancel)
            if not matches or matches[0].score < lookup.AUTO_APPLY_SCORE:
                result = _SearchResult(LookupState.NOT_FOUND)
            else:
                best = matches[0]
                try:
                    cover = service.fetch_cover(best, cancel=cancel)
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
        if not self._online_search:  # the only way into the network: guarded here
            entry.lookup = LookupState.OFF
            self.metadataChanged.emit(job_id)
            return
        entry.search_cancel.set()  # a search that still runs is outdated
        entry.search_cancel = threading.Event()
        entry.search_id += 1
        entry.lookup = LookupState.SEARCHING
        self._pool.submit(
            self._search, job_id, entry.search_id, source, entry.tags, entry.search_cancel
        )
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
        # Switched off, this only notes that the file was not searched.
        self._start_search(job_id, self._queue.job(job_id).source, entry)
        # Clips that were cut before the original had been read.
        for clip_id in self.clips_of(job_id):
            clip = self._metadata[clip_id]
            if not clip.loaded:
                _inherit(clip, entry)
                self.metadataChanged.emit(clip_id)

    @Slot(int, object)
    def _on_waveform_loaded(self, job_id: int, result: Waveform | None) -> None:
        if not self._closed and job_id in self._metadata:
            self._waveforms[job_id] = result
            for shown in (job_id, *self.clips_of(job_id)):
                self.waveformChanged.emit(shown)

    @Slot(int, object, object)
    def _on_preview_rendered(self, request: int, key: _PreviewKey, result: Preview | str) -> None:
        if self._closed:
            return
        if isinstance(result, str):
            if request == self._preview_request:
                self.previewFailed.emit(request, result)
            return
        # Kept even if nobody waits for it any more: it may be asked for again.
        previous = self._preview
        self._preview = (key, result)
        if previous is not None and previous[1].path != result.path:
            # Still open in the player at worst; then the temporary folder takes it along.
            with contextlib.suppress(OSError):
                previous[1].path.unlink(missing_ok=True)
        if request == self._preview_request:
            self.previewReady.emit(request, result)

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


def _inherit(clip: FileMetadata, origin: FileMetadata) -> None:
    """Give a clip the tags and the cover its original has right now."""
    clip.tags = origin.tags
    clip.cover, clip.cover_origin = origin.cover, origin.cover_origin
    clip.loaded = True
    clip.edited = origin.edited
    # A search that is still running reports to the original only.
    settled = origin.lookup in (LookupState.FOUND, LookupState.UNAVAILABLE)
    clip.lookup = origin.lookup if settled else LookupState.NOT_FOUND


def _convertible(job: JobSnapshot) -> bool:
    """True if JobQueue.start() would convert the job."""
    return (
        job.info is not None
        and job.info.audio is not None
        and job.state in (JobState.READY, JobState.CANCELLED, JobState.FAILED)
    )
