"""Job queue: analyse files, convert them in parallel, report progress, cancel.

Callbacks are called from worker threads, one at a time and in order, so the last
status a callback receives is always the current one. The GUI turns them into Qt
signals. Callbacks must return quickly and must not call JobQueue.wait() or close().
"""

import logging
import os
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from tonspur.core.convert import check_edit, convert
from tonspur.core.cover import load_image
from tonspur.core.errors import CancelledError, ConversionError, TonspurError
from tonspur.core.ffmpeg import Progress
from tonspur.core.formats import FORMATS, INPUT_EXTENSIONS, AudioFormat
from tonspur.core.i18n import Message, _, ngettext
from tonspur.core.metadata import Tags, check_tags
from tonspur.core.probe import ProbeResult, probe

logger = logging.getLogger(__name__)

# Number of parallel ffprobe calls when files are added.
_ANALYSIS_WORKERS = 4

# How often blocking waits wake up, so Ctrl+C is handled promptly on Windows.
_WAIT_SLICE = 0.2


def default_workers() -> int:
    """Default number of parallel ffmpeg processes: one per CPU core."""
    return max(1, os.cpu_count() or 1)


def expand_sources(paths: Iterable[Path]) -> list[Path]:
    """Replace folders by the media files directly inside them (no subfolders).

    Files given explicitly are kept even with an unknown extension. Folder contents
    are sorted by name; duplicates are dropped, the order is otherwise kept.
    """
    result: list[Path] = []
    seen: set[Path] = set()
    for path in paths:
        if path.is_dir():
            found = sorted(
                (
                    child
                    for child in path.iterdir()
                    if child.is_file() and child.suffix.lower() in INPUT_EXTENSIONS
                ),
                key=lambda child: child.name.casefold(),
            )
        else:
            found = [path]
        for item in found:
            key = item.resolve()
            if key not in seen:
                seen.add(key)
                result.append(item)
    return result


def _unexpected_error(source: Path, exc: Exception) -> Message:
    """The error of a job for an exception tonspur.core does not raise itself. It keeps
    a finished text (type and message of the exception), not the exception: that holds
    the traceback and with it the variables of the worker."""
    detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
    return Message("Unerwarteter Fehler bei {name}: {error}", name=source.name, error=detail)


@dataclass(frozen=True)
class ExportSettings:
    format: AudioFormat
    quality: int | None = None
    """kbit/s for lossy formats (None = default), must be None for WAV and FLAC."""
    out_dir: Path | None = None
    """Target folder; None = next to the source file."""
    start: float | None = None
    """Trim start in seconds of the source; None = from the beginning."""
    end: float | None = None
    """Trim end in seconds of the source; None = to the end."""
    tempo: float = 1.0
    """Tape effect 0.5-2.0: speed and pitch change together."""
    remove_vocals: bool = False
    normalize: bool = False
    """Loudness normalisation to normalize.TARGET_LUFS."""
    clip: bool = False
    """Name the result as a clip, with the trim times in the file name."""
    tags: Tags = Tags()
    """Manual tags; fields that are not None replace the source's ("" clears)."""
    cover_image: Path | None = None
    """Own cover (JPEG or PNG) instead of the source's."""
    source_cover: bool = True
    """Carry over the source's cover (ignored if cover_image is set)."""
    lookup: bool = False
    """Search tags and cover online and apply the best match if it is good enough."""

    def validate(self) -> None:
        """Raise SettingsError for settings that are invalid for every file."""
        FORMATS[self.format].check_quality(self.quality)
        check_edit(self.start, self.end, self.tempo)
        check_tags(self.tags)
        if self.cover_image is not None:
            load_image(self.cover_image)


class JobState(StrEnum):
    ANALYZING = "analyzing"
    READY = "ready"
    QUEUED = "queued"
    """Waiting for a free worker."""
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class JobSnapshot:
    """Read-only view of a job at one point in time."""

    id: int
    source: Path
    settings: ExportSettings
    state: JobState
    progress: float
    """0..1 within the current conversion."""
    info: ProbeResult | None
    output: Path | None
    """The new file; None while the job is not done."""
    error: Message | None
    """User-facing message when state is FAILED."""
    notices: tuple[Message, ...] = ()
    """User-facing hints of a finished job (no error), e.g. no vocal removal on mono."""
    parent: int | None = None
    """For a clip: the job of the file it is cut from (JobQueue.add_clip)."""


class QueuePhase(StrEnum):
    READY = "ready"
    ANALYZING = "analyzing"
    CONVERTING = "converting"
    DONE = "done"
    ERROR = "error"


@dataclass(frozen=True)
class QueueStatus:
    """Overall status of the queue, as shown in the status pill."""

    phase: QueuePhase
    total: int
    """Jobs in the current conversion run; outside a run all jobs."""
    finished: int
    """Jobs of the current run that are done, failed or cancelled."""
    running: int
    failed: int
    """Failed jobs in the whole queue."""
    fraction: float
    """Overall progress of the current run in 0..1, weighted by duration."""

    @property
    def label(self) -> str:
        """Text for the status pill (docs/design.md, "Statuspille der Warteschlange")."""
        match self.phase:
            case QueuePhase.READY:
                return _("BEREIT")
            case QueuePhase.ANALYZING:
                return _("ANALYSIERE…")
            case QueuePhase.CONVERTING:
                current = min(self.finished + 1, self.total)
                return _("KONVERTIERE {current} VON {total}").format(
                    current=current, total=self.total
                )
            case QueuePhase.DONE:
                return _("FERTIG")
            case QueuePhase.ERROR:
                return ngettext("{count} FEHLER", "{count} FEHLER", self.failed).format(
                    count=self.failed
                )


JobCallback = Callable[[JobSnapshot], None]
StatusCallback = Callable[[QueueStatus], None]

_FINISHED_STATES = (JobState.DONE, JobState.FAILED, JobState.CANCELLED)


@dataclass
class _Job:
    id: int
    source: Path
    settings: ExportSettings
    state: JobState = JobState.ANALYZING
    progress: float = 0.0
    info: ProbeResult | None = None
    output: Path | None = None
    error: Message | None = None
    notices: tuple[Message, ...] = ()
    parent: int | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    future: Future[None] | None = None

    def snapshot(self) -> JobSnapshot:
        return JobSnapshot(
            id=self.id,
            source=self.source,
            settings=self.settings,
            state=self.state,
            progress=self.progress,
            info=self.info,
            output=self.output,
            error=self.error,
            notices=self.notices,
            parent=self.parent,
        )


class JobQueue:
    """Analyses added files and converts them with up to ``max_workers`` ffmpeg
    processes at once. Use as a context manager or call close() at the end."""

    def __init__(
        self,
        *,
        max_workers: int | None = None,
        on_job_update: JobCallback | None = None,
        on_status: StatusCallback | None = None,
    ) -> None:
        self.max_workers = max_workers if max_workers is not None else default_workers()
        if self.max_workers < 1:
            raise ValueError("max_workers must be at least 1")
        self._on_job_update = on_job_update
        self._on_status = on_status

        self._lock = threading.Lock()
        self._idle = threading.Condition(self._lock)
        # Serialises callbacks so they arrive in the order the state changed.
        self._notify_lock = threading.RLock()

        self._jobs: dict[int, _Job] = {}
        self._order: list[int] = []  # as listed: every clip below its original
        self._next_id = 1
        self._run_ids: list[int] = []
        self._analyzing = 0
        self._converting = 0
        self._closed = False

        self._analysis_pool = ThreadPoolExecutor(_ANALYSIS_WORKERS, "tonspur-probe")
        self._convert_pool = ThreadPoolExecutor(self.max_workers, "tonspur-convert")

    # --- Context manager ----------------------------------------------------

    def __enter__(self) -> "JobQueue":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        """Cancel everything still running, wait for it and release the workers."""
        self.cancel_all()
        self.wait()
        with self._lock:
            self._closed = True
        self._analysis_pool.shutdown(wait=True)
        self._convert_pool.shutdown(wait=True)

    # --- Queries ------------------------------------------------------------

    def jobs(self) -> list[JobSnapshot]:
        """All jobs in the order they were added; clips follow their original."""
        with self._lock:
            return [self._jobs[job_id].snapshot() for job_id in self._order]

    def job(self, job_id: int) -> JobSnapshot:
        with self._lock:
            return self._jobs[job_id].snapshot()

    def status(self) -> QueueStatus:
        with self._lock:
            return self._status_locked()

    # --- Commands -----------------------------------------------------------

    def add(self, sources: Iterable[Path], settings: ExportSettings) -> list[int]:
        """Add files and analyse them in the background. Returns the new job ids.

        Raises SettingsError right away if ``settings`` are invalid.
        """
        settings.validate()
        with self._lock:
            self._ensure_open()
            new_jobs = []
            for source in sources:
                job = _Job(id=self._next_id, source=source, settings=settings)
                self._next_id += 1
                self._jobs[job.id] = job
                self._order.append(job.id)
                new_jobs.append(job)
            self._analyzing += len(new_jobs)
            ids = [job.id for job in new_jobs]
        self._notify(ids)
        for job_id in ids:
            self._analysis_pool.submit(self._analyze, job_id)
        return ids

    def add_clip(self, job_id: int, settings: ExportSettings) -> int:
        """Add a further job for the file of ``job_id``, usually a part of it
        (``settings.start``/``end``, ``settings.clip``). Returns its id.

        The new job needs no analysis and is listed below its original, after the
        clips that are already there. The clip of a clip belongs to the same original.

        Raises SettingsError if ``settings`` are invalid and ValueError if the file
        has not been analysed or holds no audio.
        """
        settings.validate()
        with self._lock:
            self._ensure_open()
            origin = self._jobs[job_id]
            if origin.parent is not None:
                origin = self._jobs[origin.parent]
            if origin.info is None or origin.info.audio is None:
                raise ValueError("only an analyzed file with audio can be cut")
            job = _Job(
                id=self._next_id,
                source=origin.source,
                settings=settings,
                state=JobState.READY,
                info=origin.info,
                parent=origin.id,
            )
            self._next_id += 1
            self._jobs[job.id] = job
            position = self._order.index(origin.id) + 1
            while (
                position < len(self._order)
                and self._jobs[self._order[position]].parent == origin.id
            ):
                position += 1
            self._order.insert(position, job.id)
        self._notify([job.id])
        return job.id

    def set_settings(self, job_id: int, settings: ExportSettings) -> None:
        """Replace the settings of a job, e.g. before converting it (again).

        Raises SettingsError if ``settings`` are invalid and RuntimeError if the job
        is queued or running.
        """
        settings.validate()
        with self._lock:
            job = self._jobs[job_id]
            if job.state in (JobState.QUEUED, JobState.RUNNING):
                raise RuntimeError("settings of a job cannot change while it is converted")
            job.settings = settings
        self._notify([job_id])

    def reopen(self, job_id: int) -> bool:
        """Make a finished job convertible again, e.g. because its settings changed.
        The file it wrote stays; the next conversion gets a new name. Returns False
        if the job is not done."""
        with self._lock:
            job = self._jobs[job_id]
            if job.state is not JobState.DONE:
                return False
            job.state = JobState.READY
            job.progress = 0.0
            job.output = None
            job.notices = ()
        self._notify([job_id])
        return True

    def remove(self, job_id: int) -> list[int]:
        """Take a job out of the queue, together with its clips. Whatever of them is
        being converted is cancelled first (ffmpeg stops, the unfinished file is
        deleted). Files that are already written stay. Returns the removed ids."""
        with self._lock:
            ids = [job_id] + [job.id for job in self._jobs.values() if job.parent == job_id]
            for removed in ids:
                self._cancel_locked(self._jobs[removed])
                del self._jobs[removed]
                self._order.remove(removed)
        self._notify([])
        return ids

    def start(self) -> int:
        """Convert all analysed jobs that are not done yet (ready, cancelled or
        failed during conversion). Returns how many jobs were started."""
        with self._lock:
            self._ensure_open()
            candidates = [
                job
                for job in self._jobs.values()
                if job.info is not None
                and job.info.audio is not None
                and job.state in (JobState.READY, JobState.CANCELLED, JobState.FAILED)
            ]
            if self._converting == 0:
                self._run_ids = []
            for job in candidates:
                job.state = JobState.QUEUED
                job.progress = 0.0
                job.output = None
                job.error = None
                job.notices = ()
                job.cancel = threading.Event()
                self._run_ids.append(job.id)
                self._converting += 1
                job.future = self._convert_pool.submit(self._convert, job.id)
            ids = [job.id for job in candidates]
        self._notify(ids)
        return len(ids)

    def cancel(self, job_id: int) -> None:
        """Cancel one job. A running ffmpeg is stopped and its output deleted."""
        with self._lock:
            changed = self._cancel_locked(self._jobs[job_id])
        if changed:
            self._notify([job_id])

    def cancel_all(self) -> None:
        """Cancel every queued or running job."""
        with self._lock:
            changed = [job.id for job in self._jobs.values() if self._cancel_locked(job)]
        if changed:
            self._notify(changed)

    def wait(self, timeout: float | None = None) -> bool:
        """Block until no job is being analysed or converted.

        Returns False if ``timeout`` seconds passed first.
        """
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._idle:
            while self._analyzing or self._converting:
                remaining = _WAIT_SLICE
                if deadline is not None:
                    remaining = min(remaining, deadline - time.monotonic())
                    if remaining <= 0:
                        return False
                self._idle.wait(remaining)
        return True

    # --- Workers ------------------------------------------------------------

    def _analyze(self, job_id: int) -> None:
        with self._lock:
            known = self._jobs.get(job_id)
            if known is None:  # removed in the meantime
                self._analyzing -= 1
                self._idle.notify_all()
                return
            source = known.source
        info: ProbeResult | None = None
        error: Message | None = None
        try:
            info = probe(source)
            if info.audio is None:
                raise ConversionError(Message("{name} enthält keine Tonspur.", name=source.name))
        except TonspurError as exc:
            error = Message.of(exc)
        except Exception as exc:
            logger.exception("Analysis of %s failed", source)
            error = _unexpected_error(source, exc)

        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job.info = info
                job.state = JobState.READY if error is None else JobState.FAILED
                job.error = error
            self._analyzing -= 1
            self._idle.notify_all()
        self._notify([job_id])

    def _convert(self, job_id: int) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:  # removed while it waited for a worker
                self._finish_conversion_locked()
                return
            if job.cancel.is_set():
                job.state = JobState.CANCELLED
                self._finish_conversion_locked()
                skip = True
            else:
                job.state = JobState.RUNNING
                skip = False
            source, settings, info, cancel = job.source, job.settings, job.info, job.cancel
        self._notify([job_id])
        if skip:
            return

        output: Path | None = None
        notices: tuple[Message, ...] = ()
        state = JobState.FAILED
        error: Message | None = None
        try:
            result = convert(
                source,
                settings.format,
                quality=settings.quality,
                out_dir=settings.out_dir,
                start=settings.start,
                end=settings.end,
                tempo=settings.tempo,
                remove_vocals=settings.remove_vocals,
                normalize=settings.normalize,
                clip=settings.clip,
                tags=settings.tags,
                cover_image=settings.cover_image,
                source_cover=settings.source_cover,
                lookup=settings.lookup,
                on_progress=lambda progress: self._on_progress(job_id, progress),
                cancel=cancel,
                info=info,
            )
            output, notices = result.output, result.notices
            state = JobState.DONE
        except CancelledError:
            state = JobState.CANCELLED
        except TonspurError as exc:
            error = Message.of(exc)
        except Exception as exc:
            logger.exception("Conversion of %s failed", source)
            error = _unexpected_error(source, exc)

        with self._lock:
            finished = self._jobs.get(job_id)
            if finished is not None:  # else removed while it ran
                finished.state = state
                finished.output = output
                finished.error = error
                finished.notices = notices
                finished.progress = 1.0 if state is JobState.DONE else 0.0
            self._finish_conversion_locked()
        self._notify([job_id])

    def _on_progress(self, job_id: int, progress: Progress) -> None:
        if progress.fraction is None:
            return
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job.progress = progress.fraction
        self._notify([job_id])

    # --- Internals ----------------------------------------------------------

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("JobQueue is closed")

    def _cancel_locked(self, job: _Job) -> bool:
        if job.state not in (JobState.QUEUED, JobState.RUNNING):
            return False
        job.cancel.set()
        if job.future is not None and job.future.cancel():
            # Never started: _convert will not run, so finish the job here.
            job.state = JobState.CANCELLED
            self._finish_conversion_locked()
            return True
        # Running (or about to start): _convert sees the event and finishes the job.
        return False

    def _finish_conversion_locked(self) -> None:
        self._converting -= 1
        self._idle.notify_all()

    def _status_locked(self) -> QueueStatus:
        jobs = list(self._jobs.values())
        failed = sum(job.state is JobState.FAILED for job in jobs)
        running = sum(job.state is JobState.RUNNING for job in jobs)
        run = [self._jobs[job_id] for job_id in self._run_ids if job_id in self._jobs]
        finished = sum(job.state in _FINISHED_STATES for job in run)

        if self._converting:
            phase = QueuePhase.CONVERTING
        elif self._analyzing:
            phase = QueuePhase.ANALYZING
        elif failed:
            phase = QueuePhase.ERROR
        elif jobs and all(job.state is JobState.DONE for job in jobs):
            phase = QueuePhase.DONE
        else:
            phase = QueuePhase.READY

        return QueueStatus(
            phase=phase,
            total=len(run) if phase is QueuePhase.CONVERTING else len(jobs),
            finished=finished,
            running=running,
            failed=failed,
            fraction=_run_fraction(run),
        )

    def _notify(self, job_ids: Iterable[int]) -> None:
        if self._on_job_update is None and self._on_status is None:
            return
        with self._notify_lock:
            with self._lock:
                snapshots = [
                    self._jobs[job_id].snapshot() for job_id in job_ids if job_id in self._jobs
                ]
                status = self._status_locked()
            try:
                if self._on_job_update is not None:
                    for snapshot in snapshots:
                        self._on_job_update(snapshot)
                if self._on_status is not None:
                    self._on_status(status)
            except Exception:
                logger.exception("Job queue callback failed")


def _run_fraction(run: list[_Job]) -> float:
    """Progress of a run, weighted by duration; finished jobs count as complete."""
    if not run:
        return 0.0
    total_weight = 0.0
    done_weight = 0.0
    for job in run:
        weight = job.info.duration if job.info and job.info.duration else 1.0
        share = 1.0 if job.state in _FINISHED_STATES else job.progress
        total_weight += weight
        done_weight += weight * share
    return done_weight / total_weight
