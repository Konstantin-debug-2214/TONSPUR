import sys
import threading
from collections.abc import Callable
from pathlib import Path

import pytest

from tonspur.core import ffmpeg
from tonspur.core.errors import CancelledError, FfmpegError, FfmpegNotFoundError, TonspurError
from tonspur.core.ffmpeg import Progress, ProgressParser, find_binary, run_ffmpeg, run_ffprobe

EXE = ".exe" if sys.platform == "win32" else ""


# --- find_binary -------------------------------------------------------------


def test_find_binary_prefers_vendor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    vendored = tmp_path / f"ffmpeg{EXE}"
    vendored.touch()
    monkeypatch.setattr(ffmpeg, "VENDOR_DIR", tmp_path)
    monkeypatch.setattr(ffmpeg.shutil, "which", lambda name: "/usr/bin/ffmpeg")

    assert find_binary("ffmpeg") == vendored


def test_find_binary_falls_back_to_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ffmpeg, "VENDOR_DIR", tmp_path)
    monkeypatch.setattr(ffmpeg.shutil, "which", lambda name: f"/opt/bin/{name}")

    assert find_binary("ffprobe") == Path("/opt/bin/ffprobe")


def test_find_binary_looks_next_to_frozen_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / f"ffmpeg{EXE}").touch()
    monkeypatch.setattr(ffmpeg, "VENDOR_DIR", tmp_path / "missing")
    monkeypatch.setattr(ffmpeg.shutil, "which", lambda name: None)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(bundle / "Tonspur.exe"))

    assert find_binary("ffmpeg") == bundle / f"ffmpeg{EXE}"


def test_find_binary_of_a_bundle_comes_from_its_bin_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # As PyInstaller lays it out: Tonspur/tonspur.exe and Tonspur/_internal/bin/.
    internal = tmp_path / "Tonspur" / "_internal"
    (internal / "bin").mkdir(parents=True)
    (internal / "bin" / f"ffmpeg{EXE}").touch()
    vendor = tmp_path / "vendor"
    vendor.mkdir()
    for name in ("ffmpeg", "ffprobe"):
        (vendor / f"{name}{EXE}").touch()
    monkeypatch.setattr(ffmpeg, "VENDOR_DIR", vendor)
    monkeypatch.setattr(ffmpeg.shutil, "which", lambda name: None)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(internal), raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Tonspur" / "tonspur.exe"))

    assert find_binary("ffmpeg") == internal / "bin" / f"ffmpeg{EXE}"
    with pytest.raises(FfmpegNotFoundError):
        find_binary("ffprobe")  # vendor/ belongs to the source tree, not to a bundle


def test_find_binary_raises_when_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ffmpeg, "VENDOR_DIR", tmp_path)
    monkeypatch.setattr(ffmpeg.shutil, "which", lambda name: None)

    with pytest.raises(FfmpegNotFoundError, match="ffmpeg") as exc_info:
        find_binary("ffmpeg")
    assert isinstance(exc_info.value, TonspurError)


# --- ProgressParser ----------------------------------------------------------


def feed_all(parser: ProgressParser, text: str) -> list[Progress]:
    reports = [parser.feed(line) for line in text.splitlines()]
    return [report for report in reports if report is not None]


def test_progress_parser_reports_per_block() -> None:
    parser = ProgressParser(duration=4.0)
    reports = feed_all(
        parser,
        "out_time_us=1000000\nout_time=00:00:01.000000\nspeed=10.5x\nprogress=continue\n"
        "out_time_us=4000000\nspeed=12x\nprogress=end\n",
    )

    assert reports == [
        Progress(processed=1.0, fraction=0.25, speed=10.5, done=False),
        Progress(processed=4.0, fraction=1.0, speed=12.0, done=True),
    ]


def test_progress_parser_handles_unknown_values() -> None:
    parser = ProgressParser(duration=None)
    reports = feed_all(
        parser, "out_time_us=N/A\nout_time=-00:00:00.050000\nspeed=N/A\nprogress=continue\n"
    )

    assert reports == [Progress(processed=0.0, fraction=None, speed=None, done=False)]


def test_progress_parser_falls_back_to_out_time_and_caps_fraction() -> None:
    parser = ProgressParser(duration=60.0)
    reports = feed_all(parser, "out_time=00:01:30.500000\nprogress=continue\n")

    assert reports[0].processed == pytest.approx(90.5)
    assert reports[0].fraction == 1.0


def test_progress_parser_never_runs_backwards() -> None:
    parser = ProgressParser(duration=4.0)
    reports = feed_all(
        parser,
        "out_time_us=2000000\nprogress=continue\n"
        "out_time_us=N/A\nout_time=N/A\nprogress=continue\n"
        "out_time_us=1000000\nprogress=continue\n"
        "out_time_us=3000000\nprogress=continue\n",
    )

    assert [report.processed for report in reports] == [2.0, 2.0, 2.0, 3.0]
    assert [report.fraction for report in reports] == [0.5, 0.5, 0.5, 0.75]


def test_progress_parser_ignores_noise() -> None:
    parser = ProgressParser(duration=2.0)
    assert parser.feed("") is None
    assert parser.feed("no separator here") is None


# --- run_ffmpeg / run_ffprobe ------------------------------------------------


@pytest.mark.ffmpeg
def test_run_ffmpeg_converts_and_reports_progress(
    make_audio: Callable[..., Path], media_dir: Path
) -> None:
    source = make_audio("Quelle Ä.wav", duration=3.0)
    target = media_dir / "Ziel ö ü.mp3"
    reports: list[Progress] = []

    run_ffmpeg(["-i", source, target], duration=3.0, on_progress=reports.append, output=target)

    assert target.is_file() and target.stat().st_size > 0
    assert reports, "expected at least one progress report"
    assert reports[-1].done and reports[-1].fraction == 1.0
    fractions = [r.fraction for r in reports if r.fraction is not None]
    assert fractions == sorted(fractions)


@pytest.mark.ffmpeg
def test_run_ffmpeg_returns_stderr(make_audio: Callable[..., Path]) -> None:
    source = make_audio()
    result = run_ffmpeg(["-i", source, "-af", "volumedetect", "-f", "null", "-"], loglevel="info")

    assert "mean_volume" in result.stderr


@pytest.mark.ffmpeg
def test_run_ffmpeg_failure_raises_and_removes_output(
    make_audio: Callable[..., Path], media_dir: Path
) -> None:
    source = make_audio()
    target = media_dir / "kaputt.wav"
    target.write_bytes(b"old content")

    with pytest.raises(FfmpegError) as exc_info:
        run_ffmpeg(["-i", source, "-af", "doesnotexist", target], output=target)

    assert exc_info.value.returncode not in (0, None)
    assert "doesnotexist" in str(exc_info.value)
    assert not target.exists()


@pytest.mark.ffmpeg
def test_run_ffmpeg_cancel_stops_process_and_removes_output(media_dir: Path) -> None:
    target = media_dir / "abgebrochen.wav"
    cancel = threading.Event()
    reports: list[Progress] = []

    def on_progress(progress: Progress) -> None:
        reports.append(progress)
        cancel.set()

    # -re reads the 60 s source in real time, so the job is still running when cancelled.
    args = ["-re", "-f", "lavfi", "-i", "sine=duration=60", target]
    with pytest.raises(CancelledError):
        run_ffmpeg(args, duration=60.0, on_progress=on_progress, cancel=cancel, output=target)

    assert len(reports) == 1, "no reports after the cancel request"
    assert not reports[0].done
    assert not target.exists()


class LateWatcher(threading.Thread):
    """A Thread whose cancel watcher never gets to run, as on a busy machine where
    ffmpeg ends before the watcher looks for the first time. Other threads run."""

    def start(self) -> None:
        self.skipped = getattr(self._target, "__name__", "") == "watch_cancel"  # type: ignore[attr-defined]
        if not self.skipped:
            super().start()

    def join(self, timeout: float | None = None) -> None:
        if not self.skipped:
            super().join(timeout)


@pytest.mark.ffmpeg
def test_run_ffmpeg_cancelled_while_ending_counts_as_cancelled(
    media_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cancel arrives while ffmpeg runs, but ffmpeg ends on its own before the
    watcher sees it: still cancelled, and the output is gone (no half-wanted result)."""
    monkeypatch.setattr(ffmpeg.threading, "Thread", LateWatcher)
    target = media_dir / "fast fertig.wav"
    cancel = threading.Event()

    def on_progress(progress: Progress) -> None:
        cancel.set()  # e.g. the user clicks stop just now

    args = ["-f", "lavfi", "-i", "sine=duration=1", target]
    with pytest.raises(CancelledError):
        run_ffmpeg(args, duration=1.0, on_progress=on_progress, cancel=cancel, output=target)

    assert not target.exists()


@pytest.mark.ffmpeg
def test_pipe_ffmpeg_cancelled_while_ending_counts_as_cancelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ffmpeg.threading, "Thread", LateWatcher)
    cancel = threading.Event()

    with pytest.raises(CancelledError):
        ffmpeg.pipe_ffmpeg(
            ["-f", "lavfi", "-i", "sine=duration=1", "-f", "s16le", "pipe:1"],
            on_data=lambda data: cancel.set(),
            cancel=cancel,
        )


def test_run_ffmpeg_with_cancel_already_set_does_not_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise AssertionError("ffmpeg must not be started")

    monkeypatch.setattr(ffmpeg.subprocess, "Popen", fail)
    cancel = threading.Event()
    cancel.set()

    with pytest.raises(CancelledError):
        run_ffmpeg(["-version"], cancel=cancel)


@pytest.mark.ffmpeg
def test_run_ffprobe_failure_raises(media_dir: Path) -> None:
    with pytest.raises(FfmpegError, match="ffprobe"):
        run_ffprobe([media_dir / "fehlt.wav"])
