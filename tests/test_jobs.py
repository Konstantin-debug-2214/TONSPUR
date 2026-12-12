import gc
import subprocess
import threading
import time
import types
import weakref
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from tonspur.core import convert as convert_module
from tonspur.core import ffmpeg as ffmpeg_module
from tonspur.core import i18n
from tonspur.core import jobs as jobs_module
from tonspur.core.errors import ConversionError, FfmpegError, SettingsError
from tonspur.core.formats import AudioFormat
from tonspur.core.i18n import Message
from tonspur.core.jobs import (
    ExportSettings,
    JobQueue,
    JobSnapshot,
    JobState,
    QueuePhase,
    QueueStatus,
    default_workers,
    expand_sources,
)
from tonspur.core.probe import probe

MP3 = ExportSettings(AudioFormat.MP3, quality=128)


@pytest.fixture
def ffmpeg_processes(monkeypatch: pytest.MonkeyPatch) -> list[subprocess.Popen[str]]:
    """Records every conversion process run_ffmpeg starts (not ffprobe or fixtures)."""
    started: list[subprocess.Popen[str]] = []
    original = subprocess.Popen

    def recording_popen(command: Any, *args: Any, **kwargs: Any) -> subprocess.Popen[str]:
        proc: subprocess.Popen[str] = original(command, *args, **kwargs)
        if "-progress" in command:
            started.append(proc)
        return proc

    monkeypatch.setattr(ffmpeg_module.subprocess, "Popen", recording_popen)
    return started


@pytest.fixture
def realtime(monkeypatch: pytest.MonkeyPatch) -> None:
    """Makes ffmpeg read sources named "Lang..." in real time, so they keep running."""
    original_run = convert_module.run_ffmpeg

    def run(args: list[str | Path], **kwargs: Any) -> object:
        source = Path(args[args.index("-i") + 1])
        if source.name.startswith("Lang"):
            args = ["-re", *args]
        return original_run(args, **kwargs)

    monkeypatch.setattr(convert_module, "run_ffmpeg", run)


@pytest.fixture
def queue_factory() -> Iterator[Callable[..., JobQueue]]:
    queues: list[JobQueue] = []

    def make(**kwargs: Any) -> JobQueue:
        queue = JobQueue(**kwargs)
        queues.append(queue)
        return queue

    yield make
    for queue in queues:
        queue.close()


def wait_until(condition: Callable[[], bool], timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached in time")
        time.sleep(0.05)


def run_queue(queue: JobQueue, sources: list[Path], settings: ExportSettings = MP3) -> None:
    queue.add(sources, settings)
    assert queue.wait(timeout=30)
    queue.start()
    assert queue.wait(timeout=60)


# --- Status label and helpers (no ffmpeg needed) -----------------------------


@pytest.mark.parametrize(
    ("status", "label"),
    [
        (QueueStatus(QueuePhase.READY, 3, 0, 0, 0, 0.0), "BEREIT"),
        (QueueStatus(QueuePhase.ANALYZING, 3, 0, 0, 0, 0.0), "ANALYSIERE…"),
        (QueueStatus(QueuePhase.CONVERTING, 3, 1, 2, 0, 0.5), "KONVERTIERE 2 VON 3"),
        (QueueStatus(QueuePhase.CONVERTING, 3, 3, 0, 0, 1.0), "KONVERTIERE 3 VON 3"),
        (QueueStatus(QueuePhase.DONE, 3, 3, 0, 0, 1.0), "FERTIG"),
        (QueueStatus(QueuePhase.ERROR, 3, 3, 0, 1, 1.0), "1 FEHLER"),
    ],
)
def test_status_label(status: QueueStatus, label: str) -> None:
    assert status.label == label


def test_empty_queue_is_ready(queue_factory: Callable[..., JobQueue]) -> None:
    status = queue_factory(max_workers=1).status()
    assert status.phase is QueuePhase.READY
    assert status.label == "BEREIT"


def test_default_workers_follow_cpu_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jobs_module.os, "cpu_count", lambda: 6)
    assert default_workers() == 6
    monkeypatch.setattr(jobs_module.os, "cpu_count", lambda: None)
    assert default_workers() == 1


def test_invalid_settings_rejected_on_add(queue_factory: Callable[..., JobQueue]) -> None:
    queue = queue_factory(max_workers=1)
    with pytest.raises(SettingsError):
        queue.add([Path("x.wav")], ExportSettings(AudioFormat.FLAC, quality=320))
    assert queue.jobs() == []


def test_max_workers_must_be_positive() -> None:
    with pytest.raises(ValueError):
        JobQueue(max_workers=0)


def test_expand_sources(tmp_path: Path) -> None:
    folder = tmp_path / "Ordner Ä"
    (folder / "Unterordner").mkdir(parents=True)
    for name in ["b.mp3", "A.wav", "notiz.txt", "Film.MKV", "Unterordner/tief.mp3"]:
        (folder / name).touch()
    single = tmp_path / "einzeln.xyz"
    single.touch()

    result = expand_sources([single, folder, folder / "b.mp3"])

    assert result == [single, folder / "A.wav", folder / "b.mp3", folder / "Film.MKV"]


# --- Parallel conversion -----------------------------------------------------


@pytest.mark.ffmpeg
def test_ten_files_in_parallel(
    make_audio: Callable[..., Path], queue_factory: Callable[..., JobQueue]
) -> None:
    sources = [make_audio(f"Datei {i:02d} ö.wav", duration=3.0) for i in range(10)]
    statuses: list[QueueStatus] = []
    max_running = 0

    def on_status(status: QueueStatus) -> None:
        nonlocal max_running
        statuses.append(status)
        max_running = max(max_running, status.running)

    queue = queue_factory(max_workers=4, on_status=on_status)
    run_queue(queue, sources)

    jobs = queue.jobs()
    assert [job.source for job in jobs] == sources
    assert all(job.state is JobState.DONE for job in jobs)
    assert all(job.progress == 1.0 for job in jobs)
    for job in jobs:
        assert job.output is not None and job.output.suffix == ".mp3"
        info = probe(job.output)
        assert info.audio is not None and info.audio.codec == "mp3"

    assert 1 < max_running <= 4
    phases = [status.phase for status in statuses]
    assert QueuePhase.ANALYZING in phases and QueuePhase.CONVERTING in phases
    labels = {status.label for status in statuses}
    assert "KONVERTIERE 1 VON 10" in labels and "KONVERTIERE 10 VON 10" in labels
    fractions = [s.fraction for s in statuses if s.phase is QueuePhase.CONVERTING]
    assert fractions == sorted(fractions), "overall progress never goes backwards"

    final = queue.status()
    assert final.phase is QueuePhase.DONE and final.label == "FERTIG"
    assert final.fraction == 1.0
    assert statuses[-1] == final, "the last callback reports the final status"


@pytest.mark.ffmpeg
def test_job_updates_report_progress(
    make_audio: Callable[..., Path], queue_factory: Callable[..., JobQueue]
) -> None:
    updates: list[JobSnapshot] = []
    queue = queue_factory(max_workers=2, on_job_update=updates.append)

    run_queue(queue, [make_audio(duration=5.0)])

    states = [update.state for update in updates]
    assert states[0] is JobState.ANALYZING
    assert JobState.READY in states and JobState.RUNNING in states
    assert states[-1] is JobState.DONE
    running = [u.progress for u in updates if u.state is JobState.RUNNING]
    assert running == sorted(running)


# --- Cancel ------------------------------------------------------------------


@pytest.mark.ffmpeg
@pytest.mark.usefixtures("realtime")
def test_cancel_all_mid_run(
    make_audio: Callable[..., Path],
    queue_factory: Callable[..., JobQueue],
    ffmpeg_processes: list[subprocess.Popen[str]],
) -> None:
    sources = [make_audio(f"Lang {i}.wav", duration=60.0) for i in range(6)]
    media_dir = sources[0].parent
    queue = queue_factory(max_workers=3)
    queue.add(sources, MP3)
    assert queue.wait(timeout=30)
    queue.start()

    wait_until(lambda: sum(job.progress > 0 for job in queue.jobs()) >= 3)
    queue.cancel_all()
    assert queue.wait(timeout=20)

    jobs = queue.jobs()
    assert all(job.state is JobState.CANCELLED for job in jobs)
    assert all(job.output is None for job in jobs)
    assert len(ffmpeg_processes) == 3, "queued jobs must not start ffmpeg"
    assert all(proc.poll() is not None for proc in ffmpeg_processes)
    assert sorted(media_dir.iterdir()) == sorted(sources), "no leftover files"
    status = queue.status()
    assert status.phase is QueuePhase.READY and status.failed == 0


@pytest.mark.ffmpeg
@pytest.mark.usefixtures("realtime")
def test_cancel_single_job_others_continue(
    make_audio: Callable[..., Path],
    queue_factory: Callable[..., JobQueue],
    ffmpeg_processes: list[subprocess.Popen[str]],
) -> None:
    long = make_audio("Lang.wav", duration=60.0)
    short = [make_audio(f"Kurz {i}.wav") for i in range(3)]
    queue = queue_factory(max_workers=2)
    long_id, *_ = queue.add([long, *short], MP3)
    assert queue.wait(timeout=30)
    queue.start()

    wait_until(lambda: queue.job(long_id).progress > 0)
    queue.cancel(long_id)
    assert queue.wait(timeout=30)

    states = {job.source: job.state for job in queue.jobs()}
    assert states[long] is JobState.CANCELLED
    assert all(states[path] is JobState.DONE for path in short)
    assert not long.with_suffix(".mp3").exists()
    assert all(proc.poll() is not None for proc in ffmpeg_processes)


@pytest.mark.ffmpeg
@pytest.mark.usefixtures("realtime")
def test_cancel_queued_job_never_starts(
    make_audio: Callable[..., Path],
    queue_factory: Callable[..., JobQueue],
    ffmpeg_processes: list[subprocess.Popen[str]],
) -> None:
    first, second = make_audio("Lang 1.wav", duration=60.0), make_audio("Lang 2.wav")
    queue = queue_factory(max_workers=1)
    first_id, second_id = queue.add([first, second], MP3)
    assert queue.wait(timeout=30)
    queue.start()
    wait_until(lambda: queue.job(first_id).state is JobState.RUNNING)
    # A running job first reads tags and cover; wait until ffmpeg itself has started.
    wait_until(lambda: len(ffmpeg_processes) == 1)

    queue.cancel(second_id)
    assert queue.job(second_id).state is JobState.CANCELLED
    queue.cancel(first_id)
    assert queue.wait(timeout=20)

    assert len(ffmpeg_processes) == 1


@pytest.mark.ffmpeg
@pytest.mark.usefixtures("realtime")
def test_cancelled_jobs_can_be_restarted(
    make_audio: Callable[..., Path], queue_factory: Callable[..., JobQueue]
) -> None:
    source = make_audio("Lang.wav", duration=2.0)
    queue = queue_factory(max_workers=1)
    (job_id,) = queue.add([source], MP3)
    assert queue.wait(timeout=30)
    queue.start()
    wait_until(lambda: queue.job(job_id).progress > 0)
    queue.cancel(job_id)
    assert queue.wait(timeout=30)
    assert queue.job(job_id).state is JobState.CANCELLED

    assert queue.start() == 1
    assert queue.wait(timeout=30)

    job = queue.job(job_id)
    assert job.state is JobState.DONE
    assert job.output == source.with_suffix(".mp3")
    assert queue.status().phase is QueuePhase.DONE
    assert queue.start() == 0, "done jobs are not converted again"


# --- Errors ------------------------------------------------------------------


@pytest.mark.ffmpeg
def test_broken_file_beside_healthy_ones(
    make_audio: Callable[..., Path],
    make_video: Callable[..., Path],
    queue_factory: Callable[..., JobQueue],
) -> None:
    healthy = [make_audio(f"Gut {i}.wav") for i in range(3)]
    broken = healthy[0].with_name("Kaputt.mp3")
    broken.write_text("kein Audio", encoding="utf-8")
    silent = make_video("Stumm.mp4", audio=False)
    statuses: list[QueueStatus] = []
    queue = queue_factory(max_workers=2, on_status=statuses.append)

    queue.add([healthy[0], broken, healthy[1], silent, healthy[2]], MP3)
    assert queue.wait(timeout=30)

    after_analysis = queue.status()
    assert after_analysis.phase is QueuePhase.ERROR
    assert after_analysis.label == "2 FEHLER"

    assert queue.start() == 3
    assert queue.wait(timeout=60)

    jobs = {job.source: job for job in queue.jobs()}
    assert all(jobs[path].state is JobState.DONE for path in healthy)
    assert jobs[broken].state is JobState.FAILED
    assert jobs[broken].error is not None and "Kaputt.mp3" in jobs[broken].error
    assert jobs[silent].state is JobState.FAILED
    assert jobs[silent].error is not None and "keine Tonspur" in jobs[silent].error
    final = queue.status()
    assert final.phase is QueuePhase.ERROR and final.failed == 2
    assert statuses[-1] == final


@pytest.mark.ffmpeg
def test_conversion_error_marks_only_that_job(
    make_audio: Callable[..., Path],
    queue_factory: Callable[..., JobQueue],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sources = [make_audio(f"Lied {i}.wav") for i in range(4)]
    original_convert = jobs_module.convert

    def convert(source: Path, *args: Any, **kwargs: Any) -> object:
        if source == sources[1]:
            raise FfmpegError("ffmpeg ist fehlgeschlagen (Code 1).", returncode=1)
        if source == sources[2]:
            raise RuntimeError("Programmfehler")
        return original_convert(source, *args, **kwargs)

    monkeypatch.setattr(jobs_module, "convert", convert)
    queue = queue_factory(max_workers=2)
    run_queue(queue, sources)

    states = [job.state for job in queue.jobs()]
    assert states == [JobState.DONE, JobState.FAILED, JobState.FAILED, JobState.DONE]
    errors = [job.error for job in queue.jobs()]
    assert errors[1] == "ffmpeg ist fehlgeschlagen (Code 1)."
    assert errors[2] is not None and "Unerwarteter Fehler" in errors[2]
    assert queue.status().label == "2 FEHLER"


@pytest.mark.ffmpeg
def test_failing_callback_does_not_break_the_queue(
    make_audio: Callable[..., Path], queue_factory: Callable[..., JobQueue]
) -> None:
    def broken_callback(status: QueueStatus) -> None:
        raise RuntimeError("GUI-Fehler")

    queue = queue_factory(max_workers=1, on_status=broken_callback)
    run_queue(queue, [make_audio()])

    assert queue.jobs()[0].state is JobState.DONE


def test_close_is_idempotent_and_blocks_new_work() -> None:
    queue = JobQueue(max_workers=1)
    queue.close()
    queue.close()
    with pytest.raises(RuntimeError):
        queue.add([Path("x.wav")], MP3)


def test_cancel_from_callback_does_not_deadlock(
    queue_factory: Callable[..., JobQueue], tmp_path: Path
) -> None:
    calls = threading.Event()
    queue: JobQueue

    def on_status(status: QueueStatus) -> None:
        calls.set()
        queue.cancel_all()
        queue.status()

    queue = queue_factory(max_workers=1, on_status=on_status)
    queue.add([tmp_path / "fehlt.wav"], MP3)
    assert queue.wait(timeout=10)
    assert calls.is_set()


# --- Edit settings (Phase 3) -------------------------------------------------


@pytest.mark.parametrize(
    "settings",
    [
        ExportSettings(AudioFormat.MP3, tempo=3.0),
        ExportSettings(AudioFormat.MP3, start=5.0, end=2.0),
        ExportSettings(AudioFormat.MP3, start=-1.0),
    ],
)
def test_invalid_edit_settings_rejected_on_add(
    queue_factory: Callable[..., JobQueue], settings: ExportSettings
) -> None:
    queue = queue_factory(max_workers=1)
    with pytest.raises(SettingsError):
        queue.add([Path("x.wav")], settings)


@pytest.mark.ffmpeg
def test_edit_settings_reach_the_conversion(
    make_audio: Callable[..., Path], queue_factory: Callable[..., JobQueue]
) -> None:
    source = make_audio(duration=6.0)
    settings = ExportSettings(AudioFormat.FLAC, start=1.0, end=5.0, tempo=2.0, normalize=True)
    queue = queue_factory(max_workers=1)

    run_queue(queue, [source], settings)

    (job,) = queue.jobs()
    assert job.state is JobState.DONE and job.output is not None
    duration = probe(job.output).duration
    assert duration == pytest.approx(2.0, abs=0.05)


@pytest.mark.ffmpeg
def test_mono_vocal_removal_finishes_with_notice(
    make_audio: Callable[..., Path], queue_factory: Callable[..., JobQueue]
) -> None:
    mono = make_audio("Mono.wav", channels=1)
    stereo = make_audio("Stereo.wav")
    queue = queue_factory(max_workers=2)

    run_queue(queue, [mono, stereo], ExportSettings(AudioFormat.MP3, remove_vocals=True))

    jobs = {job.source: job for job in queue.jobs()}
    assert jobs[mono].state is JobState.DONE
    # Converted without the effect: no finished job is left without a file.
    assert jobs[mono].output is not None and jobs[mono].output.is_file()
    assert jobs[mono].notices == (
        "Mono: Gesang entfernen nicht möglich, Mono.wav ohne Effekt konvertiert.",
    )
    assert jobs[stereo].output is not None and jobs[stereo].notices == ()
    assert queue.status().phase is QueuePhase.DONE


# --- Changing settings (used by the GUI before converting) -------------------


@pytest.mark.ffmpeg
def test_set_settings_applies_to_the_next_conversion(
    make_audio: Callable[..., Path], queue_factory: Callable[..., JobQueue]
) -> None:
    source = make_audio("Lied.wav", duration=1)
    queue = queue_factory(max_workers=1)
    (job_id,) = queue.add([source], MP3)
    assert queue.wait(timeout=30)

    with pytest.raises(SettingsError):
        queue.set_settings(job_id, ExportSettings(AudioFormat.FLAC, quality=320))
    assert queue.job(job_id).settings == MP3, "invalid settings change nothing"

    queue.set_settings(job_id, ExportSettings(AudioFormat.FLAC))
    queue.start()
    assert queue.wait(timeout=60)

    assert queue.job(job_id).output == source.with_suffix(".flac")


@pytest.mark.ffmpeg
@pytest.mark.usefixtures("realtime")
def test_set_settings_is_refused_while_converting(
    make_audio: Callable[..., Path], queue_factory: Callable[..., JobQueue]
) -> None:
    queue = queue_factory(max_workers=1)
    (job_id,) = queue.add([make_audio("Lang.wav", duration=60.0)], MP3)
    assert queue.wait(timeout=30)
    queue.start()

    with pytest.raises(RuntimeError):
        queue.set_settings(job_id, ExportSettings(AudioFormat.FLAC))


# --- Converting again and removing ----------------------------------------------


@pytest.mark.ffmpeg
def test_reopened_job_is_converted_again_under_a_new_name(
    make_audio: Callable[..., Path], queue_factory: Callable[..., JobQueue]
) -> None:
    source = make_audio("Lied.wav", duration=1.0)
    queue = queue_factory(max_workers=1)
    (job_id,) = queue.add([source], MP3)
    assert queue.wait(timeout=30)
    assert queue.reopen(job_id) is False, "not done yet"
    assert queue.start() == 1 and queue.wait(timeout=60)
    assert queue.start() == 0, "a finished job is not converted again by itself"

    assert queue.reopen(job_id) is True

    job = queue.job(job_id)
    assert job.state is JobState.READY and job.output is None and job.progress == 0.0
    assert queue.status().phase is QueuePhase.READY
    queue.set_settings(job_id, ExportSettings(AudioFormat.MP3, quality=192))
    assert queue.start() == 1 and queue.wait(timeout=60)
    assert queue.job(job_id).output == source.with_name("Lied (1).mp3")
    assert source.with_suffix(".mp3").exists(), "the first result stays"


@pytest.mark.ffmpeg
def test_remove_takes_the_clips_along_and_keeps_the_files(
    make_audio: Callable[..., Path], queue_factory: Callable[..., JobQueue]
) -> None:
    first = make_audio("Eins.wav", duration=2.0)
    second = make_audio("Zwei.wav", duration=2.0)
    statuses: list[QueueStatus] = []
    queue = queue_factory(max_workers=2, on_status=statuses.append)
    one, two = queue.add([first, second], MP3)
    assert queue.wait(timeout=30)
    clip = queue.add_clip(one, ExportSettings(AudioFormat.MP3, start=1.0, clip=True))
    assert queue.start() == 3 and queue.wait(timeout=60)
    reports = len(statuses)

    assert queue.remove(clip) == [clip]
    assert [job.id for job in queue.jobs()] == [one, two]
    assert queue.remove(one) == [one]
    assert len(statuses) > reports, "the status is reported after a removal"

    assert [job.id for job in queue.jobs()] == [two]
    assert queue.status().total == 1 and queue.status().phase is QueuePhase.DONE
    assert first.with_suffix(".mp3").exists(), "written files are not deleted"
    with pytest.raises(KeyError):
        queue.job(one)
    # Ids are not used twice.
    (three,) = queue.add([first], MP3)
    assert three == clip + 1
    assert queue.wait(timeout=30)
    assert queue.remove(three) == [three] and queue.remove(two) == [two]
    assert queue.jobs() == [] and queue.status().phase is QueuePhase.READY


@pytest.mark.ffmpeg
def test_remove_cancels_a_running_and_a_waiting_conversion(
    make_audio: Callable[..., Path],
    queue_factory: Callable[..., JobQueue],
    ffmpeg_processes: list[subprocess.Popen[str]],
) -> None:
    sources = [
        make_audio(f"Lang {number}.wav", duration=600.0, sample_rate=8000) for number in (1, 2)
    ]
    queue = queue_factory(max_workers=1)
    running, waiting = queue.add(sources, ExportSettings(AudioFormat.FLAC, normalize=True))
    assert queue.wait(timeout=30)
    clip = queue.add_clip(running, ExportSettings(AudioFormat.FLAC, start=1.0, clip=True))
    queue.start()
    wait_until(lambda: queue.job(running).state is JobState.RUNNING and bool(ffmpeg_processes))

    assert queue.remove(waiting) == [waiting]
    assert queue.remove(running) == [running, clip]

    assert queue.jobs() == []
    assert queue.wait(timeout=30), "nothing is left running"
    assert all(process.poll() is not None for process in ffmpeg_processes)
    assert len(ffmpeg_processes) == 1, "the waiting ones never started"
    status = queue.status()
    assert status.phase is QueuePhase.READY and status.total == 0 and status.running == 0
    assert sorted(path.name for path in sources[0].parent.glob("Lang*")) == [
        "Lang 1.wav", "Lang 2.wav",
    ]  # fmt: skip


@pytest.mark.ffmpeg
def test_remove_while_the_file_is_analysed(
    make_audio: Callable[..., Path], queue_factory: Callable[..., JobQueue]
) -> None:
    queue = queue_factory(max_workers=1)
    ids = queue.add([make_audio(f"Lied {number}.wav") for number in range(6)], MP3)
    for job_id in ids:
        queue.remove(job_id)
    assert queue.wait(timeout=30)
    assert queue.jobs() == [] and queue.status().phase is QueuePhase.READY


# --- Failed jobs keep no exception ----------------------------------------------


class _Boom(Exception):
    """An unexpected error (a Python subclass, so a weak reference can watch it)."""


class _DiskError(OSError):
    """An error of the system inside a TonspurError, as convert() raises it."""


def _tonspur_error() -> Exception:
    return ConversionError(
        Message(
            "Zielordner {folder} ist nicht beschreibbar: {error}",
            folder="Musik",
            error=_DiskError("Zugriff verweigert"),
        )
    )


def _unexpected_error() -> Exception:
    return _Boom("kaputt")


_ERRORS = {
    "tonspur": (
        _tonspur_error,
        "Zielordner Musik ist nicht beschreibbar: Zugriff verweigert",
        "Cannot write to the target folder Musik: Zugriff verweigert",
    ),
    "unexpected": (
        _unexpected_error,
        "Unerwarteter Fehler bei {name}: _Boom: kaputt",
        "Unexpected error with {name}: _Boom: kaputt",
    ),
}


def _exceptions_in(root: object) -> list[BaseException]:
    """Every exception reachable from ``root``; classes, modules and functions are not
    followed (they lead to everything)."""
    skipped = (
        type,
        types.ModuleType,
        types.FunctionType,
        types.BuiltinFunctionType,
        types.MethodType,
    )
    found: list[BaseException] = []
    seen: set[int] = set()
    todo = [root]
    while todo:
        item = todo.pop()
        if id(item) in seen or isinstance(item, skipped):
            continue
        seen.add(id(item))
        if isinstance(item, BaseException):
            found.append(item)
        todo.extend(gc.get_referents(item))
    return found


def _raising(make: Callable[[], Exception], raised: list[weakref.ref[BaseException]]) -> Any:
    """A stand-in for probe or convert that raises ``make()`` and watches the exception
    and the one inside it."""

    def fail(*args: Any, **kwargs: Any) -> Any:
        exc = make()
        raised.append(weakref.ref(exc))
        inner = exc.args[0]._fields.get("error") if isinstance(exc, ConversionError) else None
        if isinstance(inner, BaseException):
            raised.append(weakref.ref(inner))
        raise exc

    return fail


@pytest.fixture
def quiet_jobs(monkeypatch: pytest.MonkeyPatch) -> None:
    """pytest keeps every log record, and logger.exception puts the exception in it."""
    monkeypatch.setattr(jobs_module.logger, "disabled", True)


def _check_failed_job(job: JobSnapshot, raised: list[weakref.ref[BaseException]]) -> None:
    assert job.state is JobState.FAILED
    assert _exceptions_in(job) == []
    del job
    gc.collect()
    assert raised and all(ref() is None for ref in raised)


def test_exceptions_in_finds_a_kept_exception() -> None:
    boom = _Boom("kaputt")
    assert _exceptions_in(types.SimpleNamespace(errors=(boom,))) == [boom]


@pytest.mark.usefixtures("quiet_jobs")
@pytest.mark.parametrize("kind", _ERRORS)
def test_failed_analysis_keeps_no_exception(
    kind: str,
    tmp_path: Path,
    queue_factory: Callable[..., JobQueue],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    make, german, _english = _ERRORS[kind]
    raised: list[weakref.ref[BaseException]] = []
    monkeypatch.setattr(jobs_module, "probe", _raising(make, raised))
    queue = queue_factory(max_workers=1)

    queue.add([tmp_path / "Lied.wav"], MP3)
    assert queue.wait(timeout=30)

    [job] = queue.jobs()
    assert job.error == german.format(name="Lied.wav")
    _check_failed_job(job, raised)


@pytest.mark.ffmpeg
@pytest.mark.usefixtures("quiet_jobs")
@pytest.mark.parametrize("kind", _ERRORS)
def test_failed_conversion_keeps_no_exception(
    kind: str,
    make_audio: Callable[..., Path],
    queue_factory: Callable[..., JobQueue],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    make, german, _english = _ERRORS[kind]
    raised: list[weakref.ref[BaseException]] = []
    monkeypatch.setattr(jobs_module, "convert", _raising(make, raised))
    queue = queue_factory(max_workers=1)

    run_queue(queue, [make_audio("Lied.wav")])

    [job] = queue.jobs()
    assert job.error == german.format(name="Lied.wav")
    _check_failed_job(job, raised)


@pytest.mark.usefixtures("quiet_jobs")
@pytest.mark.parametrize("kind", _ERRORS)
def test_error_of_a_failed_job_follows_the_language(
    kind: str,
    tmp_path: Path,
    queue_factory: Callable[..., JobQueue],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    make, german, english = _ERRORS[kind]
    monkeypatch.setattr(jobs_module, "probe", _raising(make, []))
    queue = queue_factory(max_workers=1)
    queue.add([tmp_path / "Lied.wav"], MP3)
    assert queue.wait(timeout=30)
    [job] = queue.jobs()
    assert job.error is not None
    assert str(job.error) == german.format(name="Lied.wav")

    i18n.set_language("en")

    assert str(job.error) == english.format(name="Lied.wav")
    [again] = queue.jobs()
    assert str(again.error) == english.format(name="Lied.wav")
