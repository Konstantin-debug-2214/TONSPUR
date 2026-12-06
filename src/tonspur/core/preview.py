"""Preview audio: the source after the same filter chain as the export, as raw PCM.

Trim, tape effect and vocal removal are rendered into the PCM by ffmpeg, with the
filters convert.py builds for the export. Loudness normalisation is not rendered: the
loudness is measured in the same ffmpeg run and the preview only carries the
resulting gain, which the player applies while playing (apply_gain). Playing the
PCM is up to the GUI.
"""

import contextlib
import functools
import logging
import threading
from array import array
from dataclasses import dataclass
from pathlib import Path

from tonspur.core import normalize as loudness
from tonspur.core.convert import (
    FALLBACK_SAMPLE_RATE,
    build_filters,
    check_edit,
    expected_duration,
    resolve_trim,
    vocal_removal_notice,
)
from tonspur.core.errors import ConversionError
from tonspur.core.ffmpeg import ProgressCallback, run_ffmpeg
from tonspur.core.i18n import Message
from tonspur.core.probe import ProbeResult, probe

logger = logging.getLogger(__name__)

BYTES_PER_SAMPLE = 2
"""The PCM is signed 16 bit, little endian, channels interleaved."""

MAX_CHANNELS = 2
"""Sources with more channels are mixed down to stereo for listening."""

_FULL_SCALE = 32768


@dataclass(frozen=True)
class Preview:
    """Rendered preview of one file."""

    path: Path
    """Raw PCM (see BYTES_PER_SAMPLE) without a header."""
    sample_rate: int
    channels: int
    frames: int
    start: float
    """Where the preview begins in the source, in seconds (the trim start)."""
    tempo: float
    gain_db: float = 0.0
    """Gain of the loudness normalisation, to be applied while playing; 0 without."""
    notices: tuple[Message, ...] = ()
    """User-facing hints, e.g. that the target loudness is out of reach."""

    @property
    def bytes_per_frame(self) -> int:
        return BYTES_PER_SAMPLE * self.channels

    @property
    def duration(self) -> float:
        """Length of the preview in seconds, as the export will be."""
        return self.frames / self.sample_rate

    def source_time(self, seconds: float) -> float:
        """Position in the source that is heard ``seconds`` into the preview."""
        return self.start + seconds * self.tempo

    def preview_time(self, source_seconds: float) -> float:
        """Position in the preview for a position in the source, kept inside it."""
        return min(max((source_seconds - self.start) / self.tempo, 0.0), self.duration)


def render_preview(
    source: Path,
    target: Path,
    *,
    start: float | None = None,
    end: float | None = None,
    tempo: float = 1.0,
    remove_vocals: bool = False,
    normalize: bool = False,
    on_progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
    info: ProbeResult | None = None,
) -> Preview:
    """Write the preview of ``source`` as raw PCM to ``target`` (overwritten).

    The edits mean the same as for convert(). With ``normalize`` the edited signal is
    measured on the way and Preview.gain_db tells the gain the export would apply;
    the PCM itself stays as it is. One ffmpeg run in any case; call it from a worker
    thread.

    A source that is not stereo is rendered without vocal removal, with a notice.

    Raises SettingsError, ProbeError, ConversionError, FfmpegError or CancelledError;
    ``target`` is removed then.
    """
    check_edit(start, end, tempo)
    if info is None:
        info = probe(source)
    stream = info.audio
    if stream is None:
        raise ConversionError(Message("{name} enthält keine Tonspur.", name=source.name))
    notices: list[Message] = []
    if remove_vocals and stream.channels != 2:
        # As in the export: without the effect, and a notice says so.
        notices.append(vocal_removal_notice(source.name, stream.channels))
        remove_vocals = False

    start, end = resolve_trim(start, end, info.duration, source.name)
    sample_rate = stream.sample_rate or FALLBACK_SAMPLE_RATE
    channels = min(stream.channels or MAX_CHANNELS, MAX_CHANNELS)
    filters = build_filters(
        sample_rate=sample_rate, start=start, end=end, tempo=tempo, remove_vocals=remove_vocals
    )
    duration = expected_duration(info.duration, start, end, tempo)
    pcm: list[str | Path] = ["-f", "s16le", "-c:a", "pcm_s16le", "-ac", str(channels)]
    pcm += ["-ar", str(sample_rate), target]

    args: list[str | Path] = ["-i", source]
    if normalize:
        # One run: the edited signal goes to the PCM file and, unchanged, to the meter.
        chain = ",".join([*filters, "asplit[listen][meter]"])
        graph = f"[0:{stream.index}]{chain};[meter]{loudness.measure_filter()}[measured]"
        args += ["-filter_complex", graph, "-map", "[listen]", *pcm]
        args += ["-map", "[measured]", "-f", "null", "-"]
    else:
        args += ["-map", f"0:{stream.index}"]
        if filters:
            args += ["-af", ",".join(filters)]
        args += pcm

    logger.info("Rendering preview of %s", source)
    try:
        result = run_ffmpeg(
            args,
            duration=duration,
            on_progress=on_progress,
            cancel=cancel,
            output=target,
            loglevel="info" if normalize else "error",
        )
        size = target.stat().st_size
    except BaseException:
        with contextlib.suppress(OSError):
            target.unlink(missing_ok=True)
        raise

    gain_db = 0.0
    if normalize:
        measurement = loudness.parse_measurement(result.stderr)
        if measurement.is_silent:
            notices.append(loudness.silence_notice(source.name))
        else:
            plan = loudness.plan_gain(measurement)
            gain_db = plan.gain_db
            if plan.limited_by_peak:
                notices.append(loudness.limit_notice(source.name, plan))
            # Prepared here, so the player does not stall when it starts.
            _gain_table(round(gain_db, 2))
    return Preview(
        path=target,
        sample_rate=sample_rate,
        channels=channels,
        frames=size // (BYTES_PER_SAMPLE * channels),
        start=start or 0.0,
        tempo=tempo,
        gain_db=gain_db,
        notices=tuple(notices),
    )


@functools.lru_cache(maxsize=4)
def _gain_table(gain_db: float) -> array[int]:
    """Every 16-bit sample value after the gain, indexed by its unsigned bit pattern."""
    factor = 10 ** (gain_db / 20)
    table = array("h", bytes(2 * 65536))
    for value in range(-_FULL_SCALE, _FULL_SCALE):
        table[value & 0xFFFF] = min(max(round(value * factor), -_FULL_SCALE), _FULL_SCALE - 1)
    return table


def apply_gain(pcm: bytes, gain_db: float) -> bytes:
    """``pcm`` (16 bit, little endian) made louder or quieter by ``gain_db``.

    Meant for the piece that is about to be played, not for whole files. Values
    beyond full scale are clipped.
    """
    if gain_db == 0.0 or not pcm:
        return pcm
    # Two decimals, as the export passes the gain to ffmpeg's volume filter.
    table = _gain_table(round(gain_db, 2))
    samples = array("H")
    samples.frombytes(pcm[: len(pcm) - len(pcm) % BYTES_PER_SAMPLE])
    return array("h", map(table.__getitem__, samples)).tobytes()
