"""Peak levels for drawing the waveform of a file.

ffmpeg decodes the audio to mono at a low sample rate; of every small stretch of it
only the highest level is kept. That is quick, needs little memory and is all a
picture of a few hundred bars can show. Results are cached per file.
"""

import logging
import math
import threading
from array import array
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from tonspur.core.errors import ConversionError
from tonspur.core.ffmpeg import pipe_ffmpeg
from tonspur.core.i18n import Message
from tonspur.core.probe import ProbeResult, probe

logger = logging.getLogger(__name__)

SAMPLE_RATE = 8000
"""Rate the audio is decoded at, in Hz; plenty for peaks."""

TARGET_PEAKS = 4000
"""About how many peaks a file is reduced to, whatever its length."""

MIN_SAMPLES_PER_PEAK = 40
"""Shortest stretch one peak covers (5 ms); short files get fewer peaks instead."""

_FULL_SCALE = 32768  # 16 bit
_CACHE_ENTRIES = 64


@dataclass(frozen=True)
class Waveform:
    """Peak levels of a file from its beginning to its end."""

    peaks: tuple[float, ...]
    """Highest level of each stretch, 0 (silence) to 1 (full scale)."""
    seconds_per_peak: float

    @property
    def duration(self) -> float:
        return len(self.peaks) * self.seconds_per_peak

    def bars(self, count: int) -> list[float]:
        """The waveform as ``count`` equally long bars: the highest peak within each."""
        if count <= 0:
            return []
        total = len(self.peaks)
        if total == 0:
            return [0.0] * count
        result = []
        for index in range(count):
            first = index * total // count
            last = max((index + 1) * total // count, first + 1)
            result.append(max(self.peaks[first:last]))
        return result


def samples_per_peak(duration: float | None) -> int:
    """How many decoded samples one peak covers for a file of ``duration`` seconds."""
    if duration is None or not math.isfinite(duration) or duration <= 0:
        return MIN_SAMPLES_PER_PEAK
    return max(MIN_SAMPLES_PER_PEAK, math.ceil(duration * SAMPLE_RATE / TARGET_PEAKS))


class PeakBuilder:
    """Collects peaks from mono 16-bit PCM (little endian) that arrives in pieces."""

    def __init__(self, samples_per_peak: int) -> None:
        if samples_per_peak < 1:
            raise ValueError("samples_per_peak must be at least 1")
        self._size = samples_per_peak
        self._peaks: list[float] = []
        self._rest = b""  # bytes of a stretch that is not complete yet

    def feed(self, data: bytes) -> None:
        data = self._rest + data
        usable = len(data) - len(data) % (2 * self._size)
        self._rest = data[usable:]
        samples = array("h")
        samples.frombytes(data[:usable])
        for first in range(0, len(samples), self._size):
            self._peaks.append(_peak(samples[first : first + self._size]))

    def finish(self) -> tuple[float, ...]:
        """All peaks; a last, shorter stretch counts as well."""
        rest = self._rest[: len(self._rest) - len(self._rest) % 2]
        self._rest = b""
        if rest:
            samples = array("h")
            samples.frombytes(rest)
            self._peaks.append(_peak(samples))
        return tuple(self._peaks)


def _peak(samples: array[int]) -> float:
    return max(max(samples), -min(samples)) / _FULL_SCALE


def compute_waveform(
    source: Path,
    *,
    info: ProbeResult | None = None,
    cancel: threading.Event | None = None,
) -> Waveform:
    """Decode the first audio stream of ``source`` and reduce it to peaks.

    Takes a moment for long files, so call it from a worker thread. Raises
    ProbeError, ConversionError (no audio), FfmpegError or CancelledError.
    """
    if info is None:
        info = probe(source)
    stream = info.audio
    if stream is None:
        raise ConversionError(Message("{name} enthält keine Tonspur.", name=source.name))
    size = samples_per_peak(info.duration)
    builder = PeakBuilder(size)
    args: list[str | Path] = ["-i", source, "-map", f"0:{stream.index}"]
    args += ["-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-c:a", "pcm_s16le", "pipe:1"]
    pipe_ffmpeg(args, on_data=builder.feed, cancel=cancel)
    return Waveform(peaks=builder.finish(), seconds_per_peak=size / SAMPLE_RATE)


class WaveformCache:
    """Waveforms by file. A file that changed on disk is computed anew."""

    def __init__(self, max_entries: int = _CACHE_ENTRIES) -> None:
        self._max_entries = max_entries
        self._lock = threading.Lock()
        self._entries: OrderedDict[tuple[Path, int, int], Waveform] = OrderedDict()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def get(self, source: Path) -> Waveform | None:
        """The cached waveform of ``source``, None if there is none (yet)."""
        key = _cache_key(source)
        if key is None:
            return None
        with self._lock:
            waveform = self._entries.get(key)
            if waveform is not None:
                self._entries.move_to_end(key)
            return waveform

    def load(
        self,
        source: Path,
        *,
        info: ProbeResult | None = None,
        cancel: threading.Event | None = None,
    ) -> Waveform:
        """The waveform of ``source``: from the cache or computed and then cached."""
        cached = self.get(source)
        if cached is not None:
            return cached
        key = _cache_key(source)
        waveform = compute_waveform(source, info=info, cancel=cancel)
        if key is not None:
            with self._lock:
                self._entries[key] = waveform
                self._entries.move_to_end(key)
                while len(self._entries) > self._max_entries:
                    self._entries.popitem(last=False)
        return waveform

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


def _cache_key(source: Path) -> tuple[Path, int, int] | None:
    try:
        stat = source.stat()
    except OSError:
        return None
    return source.resolve(), stat.st_mtime_ns, stat.st_size


_default_cache = WaveformCache()


def default_cache() -> WaveformCache:
    """The cache shared by everything in this process."""
    return _default_cache
