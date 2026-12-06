"""Locate and run the external ffmpeg binaries.

Binaries are searched in ``vendor/`` in the project root, then in ``PATH``. A frozen
bundle (PyInstaller) brings its own: there they are searched in ``bin/`` of the bundle
and next to the executable, then in ``PATH``; ``vendor/`` plays no part.
"""

import logging
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from tonspur.core.errors import CancelledError, FfmpegError, FfmpegNotFoundError
from tonspur.core.i18n import Message

logger = logging.getLogger(__name__)

# src/tonspur/core/ffmpeg.py -> project root
VENDOR_DIR = Path(__file__).resolve().parents[3] / "vendor"

# Seconds ffmpeg gets to finish after "q" before it is killed.
GRACEFUL_STOP_TIMEOUT = 5.0

# How often the cancel watcher checks the cancel event, in seconds.
_CANCEL_POLL_INTERVAL = 0.1

# Number of stderr lines quoted in error messages.
_ERROR_TAIL_LINES = 5

LOCAL_PROTOCOLS = ("-protocol_whitelist", "file,pipe")
"""Every input of ffmpeg and ffprobe may only be read from a file or a pipe. ffmpeg
detects the format by content, not by extension: without this, a file that is really
a playlist could make it fetch URLs from the network."""


def _local_inputs(args: Sequence[str | Path]) -> list[str]:
    """``args`` with LOCAL_PROTOCOLS in front of every input (``-i``)."""
    command: list[str] = []
    for arg in args:
        if str(arg) == "-i":
            command.extend(LOCAL_PROTOCOLS)
        command.append(str(arg))
    return command


if sys.platform == "win32":
    # Keep ffmpeg from opening a console window when started from the GUI.
    CREATIONFLAGS = subprocess.CREATE_NO_WINDOW
else:
    CREATIONFLAGS = 0


def _executable_name(name: str) -> str:
    return f"{name}.exe" if sys.platform == "win32" else name


def _search_dirs() -> list[Path]:
    if getattr(sys, "frozen", False):
        executable_dir = Path(sys.executable).parent
        # PyInstaller unpacks into sys._MEIPASS (onedir: the folder _internal).
        bundle = Path(getattr(sys, "_MEIPASS", executable_dir))
        return [bundle / "bin", executable_dir]
    return [VENDOR_DIR]


def find_binary(name: str) -> Path:
    """Return the path of an external binary such as ``"ffmpeg"`` or ``"ffprobe"``.

    Raises FfmpegNotFoundError if it is neither in ``vendor/`` (frozen: in the
    bundle) nor in ``PATH``.
    """
    executable = _executable_name(name)
    for directory in _search_dirs():
        candidate = directory / executable
        if candidate.is_file():
            return candidate
    on_path = shutil.which(name)
    if on_path is not None:
        return Path(on_path)
    raise FfmpegNotFoundError(name)


# --- Progress ----------------------------------------------------------------


@dataclass(frozen=True)
class Progress:
    """One progress report from ffmpeg."""

    processed: float
    """Seconds of output written so far."""
    fraction: float | None
    """Share of the total duration in 0..1, or None if the duration is unknown."""
    speed: float | None
    """Processing speed relative to real time, e.g. 12.5 for 12.5x."""
    done: bool
    """True for the final report."""


ProgressCallback = Callable[[Progress], None]


def _parse_seconds(values: dict[str, str]) -> float:
    raw_us = values.get("out_time_us", "N/A")
    if raw_us not in ("", "N/A"):
        try:
            return max(int(raw_us) / 1_000_000, 0.0)
        except ValueError:
            pass
    raw = values.get("out_time", "N/A")
    if raw in ("", "N/A"):
        return 0.0
    sign = -1.0 if raw.startswith("-") else 1.0
    try:
        hours, minutes, seconds = raw.lstrip("-").split(":")
        total = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    except ValueError:
        return 0.0
    return max(sign * total, 0.0)


def _parse_speed(raw: str | None) -> float | None:
    if raw is None:
        return None
    try:
        return float(raw.strip().rstrip("x"))
    except ValueError:
        return None


class ProgressParser:
    """Turns the ``key=value`` lines of ``-progress`` into Progress reports.

    ffmpeg writes blocks of key-value lines, each block closed by
    ``progress=continue`` or ``progress=end``. The time never runs backwards: now and
    then ffmpeg reports a block without a time ("N/A") in the middle of a run.
    """

    def __init__(self, duration: float | None = None) -> None:
        self._duration = duration if duration and duration > 0 else None
        self._values: dict[str, str] = {}
        self._processed = 0.0

    def feed(self, line: str) -> Progress | None:
        """Feed one line; returns a report when a block is complete."""
        key, sep, value = line.strip().partition("=")
        if not sep:
            return None
        if key != "progress":
            self._values[key] = value.strip()
            return None

        done = value.strip() == "end"
        processed = self._processed = max(_parse_seconds(self._values), self._processed)
        if done:
            fraction: float | None = 1.0
        elif self._duration is not None:
            fraction = min(processed / self._duration, 1.0)
        else:
            fraction = None
        speed = _parse_speed(self._values.get("speed"))
        self._values = {}
        return Progress(processed=processed, fraction=fraction, speed=speed, done=done)


# --- Running processes -------------------------------------------------------


@dataclass(frozen=True)
class FfmpegResult:
    """Outcome of a successful ffmpeg run."""

    stderr: str
    """Everything ffmpeg wrote to stderr (e.g. loudnorm measurements)."""


def _error_message(tool: str, returncode: int | None, stderr_lines: Sequence[str]) -> Message:
    tail = [line.strip() for line in stderr_lines if line.strip()][-_ERROR_TAIL_LINES:]
    message = Message("{tool} ist fehlgeschlagen (Code {code}).", tool=tool, code=returncode)
    if tail:
        message += " " + " ".join(tail)
    return message


def _stop_process(proc: subprocess.Popen[str]) -> None:
    """End ffmpeg gracefully with "q", kill it if it does not react."""
    if proc.poll() is not None:
        return
    try:
        if proc.stdin is not None:
            proc.stdin.write("q")
            proc.stdin.flush()
            proc.stdin.close()
    except (OSError, ValueError):
        pass
    try:
        proc.wait(timeout=GRACEFUL_STOP_TIMEOUT)
    except subprocess.TimeoutExpired:
        logger.warning("ffmpeg does not react to q, the process is killed")
        proc.kill()
        proc.wait()


def _remove_output(output: Path | None) -> None:
    if output is None:
        return
    try:
        output.unlink(missing_ok=True)
    except OSError:
        logger.warning("Could not remove incomplete output %s", output, exc_info=True)


def run_ffmpeg(
    args: Sequence[str | Path],
    *,
    duration: float | None = None,
    on_progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
    output: Path | None = None,
    loglevel: str = "error",
) -> FfmpegResult:
    """Run ffmpeg with ``args`` and report progress.

    ``args`` are the inputs, filters and outputs; global options such as
    ``-progress pipe:1`` and ``-y`` are added here. Existing output files are
    overwritten, so callers choose the target path beforehand.

    ``duration`` is the expected output length in seconds, used to compute
    ``Progress.fraction``. If ``cancel`` is set, ffmpeg is stopped and
    CancelledError is raised. On failure or cancellation ``output`` is deleted.
    """
    if cancel is not None and cancel.is_set():
        raise CancelledError()

    command = [
        str(find_binary("ffmpeg")),
        "-hide_banner",
        "-nostats",
        "-loglevel",
        loglevel,
        "-progress",
        "pipe:1",
        "-y",
        *_local_inputs(args),
    ]
    logger.debug("Running %s", command)

    try:
        proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=CREATIONFLAGS,
        )
    except OSError as exc:
        raise FfmpegError(
            Message("{tool} konnte nicht gestartet werden: {error}", tool="ffmpeg", error=exc)
        ) from exc

    stderr_lines: list[str] = []
    stopped_by_cancel = threading.Event()

    def read_stderr() -> None:
        assert proc.stderr is not None
        for line in proc.stderr:
            stderr_lines.append(line)
            logger.debug("ffmpeg: %s", line.rstrip())

    def watch_cancel() -> None:
        assert cancel is not None
        while proc.poll() is None:
            if cancel.wait(_CANCEL_POLL_INTERVAL):
                stopped_by_cancel.set()
                _stop_process(proc)
                return

    threads = [threading.Thread(target=read_stderr, daemon=True)]
    if cancel is not None:
        threads.append(threading.Thread(target=watch_cancel, daemon=True))

    with proc:
        for thread in threads:
            thread.start()
        try:
            parser = ProgressParser(duration)
            assert proc.stdout is not None
            for line in proc.stdout:
                progress = parser.feed(line)
                # After a cancel request ffmpeg still reports "end"; do not pass that on.
                cancelled = cancel is not None and cancel.is_set()
                if progress is not None and on_progress is not None and not cancelled:
                    on_progress(progress)
            proc.wait()
        except BaseException:
            _stop_process(proc)
            _remove_output(output)
            raise
        finally:
            for thread in threads:
                thread.join()

    # Also when ffmpeg ended on its own before the watcher saw the cancel: a run that
    # was cancelled before it returned never counts as done.
    if stopped_by_cancel.is_set() or (cancel is not None and cancel.is_set()):
        _remove_output(output)
        raise CancelledError()

    stderr = "".join(stderr_lines)
    if proc.returncode != 0:
        _remove_output(output)
        raise FfmpegError(
            _error_message("ffmpeg", proc.returncode, stderr_lines),
            returncode=proc.returncode,
            stderr=stderr,
        )
    return FfmpegResult(stderr=stderr)


DataCallback = Callable[[bytes], None]

# Bytes read from ffmpeg's stdout at a time.
_PIPE_CHUNK = 1 << 16


def pipe_ffmpeg(
    args: Sequence[str | Path],
    *,
    on_data: DataCallback,
    cancel: threading.Event | None = None,
    loglevel: str = "error",
) -> FfmpegResult:
    """Run ffmpeg with ``args`` and hand everything it writes to stdout to ``on_data``.

    For raw data such as decoded PCM: the last output in ``args`` must be ``pipe:1``.
    There is no progress report. If ``cancel`` is set, ffmpeg is killed (there is no
    file it would have to finish) and CancelledError is raised.
    """
    if cancel is not None and cancel.is_set():
        raise CancelledError()

    command = [
        str(find_binary("ffmpeg")),
        "-hide_banner",
        "-nostats",
        "-loglevel",
        loglevel,
        *_local_inputs(args),
    ]
    logger.debug("Running %s", command)
    try:
        proc = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=CREATIONFLAGS,
        )
    except OSError as exc:
        raise FfmpegError(
            Message("{tool} konnte nicht gestartet werden: {error}", tool="ffmpeg", error=exc)
        ) from exc

    stderr_lines: list[str] = []
    stopped_by_cancel = threading.Event()

    def read_stderr() -> None:
        assert proc.stderr is not None
        for raw in proc.stderr:
            stderr_lines.append(raw.decode("utf-8", "replace"))

    def watch_cancel() -> None:
        assert cancel is not None
        while proc.poll() is None:
            if cancel.wait(_CANCEL_POLL_INTERVAL):
                stopped_by_cancel.set()
                proc.kill()
                return

    threads = [threading.Thread(target=read_stderr, daemon=True)]
    if cancel is not None:
        threads.append(threading.Thread(target=watch_cancel, daemon=True))

    with proc:
        for thread in threads:
            thread.start()
        try:
            assert proc.stdout is not None
            while chunk := proc.stdout.read(_PIPE_CHUNK):
                on_data(chunk)
            proc.wait()
        except BaseException:
            proc.kill()
            raise
        finally:
            for thread in threads:
                thread.join()

    if stopped_by_cancel.is_set() or (cancel is not None and cancel.is_set()):
        raise CancelledError()  # see run_ffmpeg
    stderr = "".join(stderr_lines)
    if proc.returncode != 0:
        raise FfmpegError(
            _error_message("ffmpeg", proc.returncode, stderr_lines),
            returncode=proc.returncode,
            stderr=stderr,
        )
    return FfmpegResult(stderr=stderr)


def run_ffprobe(args: Sequence[str | Path], *, timeout: float = 60.0) -> str:
    """Run ffprobe with ``args`` and return its stdout.

    Raises FfmpegError if ffprobe fails or does not finish within ``timeout`` seconds.
    """
    # ffprobe takes a single input without -i; the option applies to it.
    command = [
        str(find_binary("ffprobe")),
        "-hide_banner",
        *LOCAL_PROTOCOLS,
        *(str(arg) for arg in args),
    ]
    logger.debug("Running %s", command)
    try:
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            creationflags=CREATIONFLAGS,
        )
    except subprocess.TimeoutExpired as exc:
        raise FfmpegError(
            Message("ffprobe hat nach {seconds} s nicht geantwortet.", seconds=f"{timeout:.0f}")
        ) from exc
    except OSError as exc:
        raise FfmpegError(
            Message("{tool} konnte nicht gestartet werden: {error}", tool="ffprobe", error=exc)
        ) from exc

    if result.returncode != 0:
        raise FfmpegError(
            _error_message("ffprobe", result.returncode, result.stderr.splitlines()),
            returncode=result.returncode,
            stderr=result.stderr,
        )
    return result.stdout
