"""Extract audio from videos and convert between audio formats."""

import contextlib
import itertools
import logging
import threading
from pathlib import Path

from tonspur.core.errors import ConversionError
from tonspur.core.ffmpeg import ProgressCallback, run_ffmpeg
from tonspur.core.formats import FORMATS, AudioFormat
from tonspur.core.probe import ProbeResult, probe

logger = logging.getLogger(__name__)


def target_path(source: Path, fmt: AudioFormat, out_dir: Path | None = None) -> Path:
    """Desired output path: source name with the new extension, in ``out_dir`` or next
    to the source. Conflicts are resolved later by reserve_unique_path."""
    directory = out_dir if out_dir is not None else source.parent
    return directory / f"{source.stem}{FORMATS[fmt].extension}"


def reserve_unique_path(path: Path) -> Path:
    """Create an empty placeholder at ``path`` or, if taken, at ``name (1).ext``,
    ``name (2).ext`` and so on, and return it.

    Creating the file atomically keeps parallel jobs from choosing the same name.
    Existing files are never touched.
    """
    for number in itertools.count():
        candidate = path if number == 0 else path.with_name(f"{path.stem} ({number}){path.suffix}")
        try:
            with candidate.open("xb"):
                pass
        except FileExistsError:
            continue
        return candidate
    raise AssertionError("unreachable")


def convert(
    source: Path,
    fmt: AudioFormat,
    *,
    quality: int | None = None,
    out_dir: Path | None = None,
    on_progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
    info: ProbeResult | None = None,
) -> Path:
    """Convert the first audio stream of ``source`` (audio or video) to ``fmt``.

    ``quality`` is in kbit/s for lossy formats (default DEFAULT_QUALITY) and must be
    None for WAV and FLAC. The result goes to ``out_dir`` (created if missing) or
    next to the source; an existing file is never overwritten, the name gets
    " (1)", " (2)", ... instead. Returns the path of the new file.

    ``info`` is an existing probe result of ``source``; without it the file is probed.

    Raises SettingsError, ProbeError, ConversionError, FfmpegError or CancelledError.
    """
    spec = FORMATS[fmt]
    spec.check_quality(quality)

    if info is None:
        info = probe(source)
    stream = info.audio
    if stream is None:
        raise ConversionError(f"{source.name} enthält keine Tonspur.")

    directory = out_dir if out_dir is not None else source.parent
    try:
        directory.mkdir(parents=True, exist_ok=True)
        target = reserve_unique_path(target_path(source, fmt, out_dir))
    except OSError as exc:
        raise ConversionError(f"Zielordner {directory} ist nicht beschreibbar: {exc}") from exc

    args: list[str | Path] = [
        "-i",
        source,
        "-map",
        f"0:{stream.index}",
        *spec.encoder_args(quality, stream.bits_per_sample),
        *spec.muxer_args,
        "-f",
        spec.container,
        target,
    ]
    logger.info("Converting %s -> %s", source, target)
    try:
        run_ffmpeg(
            args,
            duration=info.duration,
            on_progress=on_progress,
            cancel=cancel,
            output=target,
        )
    except BaseException:
        # run_ffmpeg removes the output itself, except when it never started.
        with contextlib.suppress(OSError):
            target.unlink(missing_ok=True)
        raise
    return target
