"""Phase 6: peak levels for the waveform and their cache."""

import math
import os
import struct
import threading
from collections.abc import Callable
from pathlib import Path

import pytest

from tonspur.core import waveform
from tonspur.core.errors import CancelledError, ConversionError
from tonspur.core.waveform import (
    MIN_SAMPLES_PER_PEAK,
    SAMPLE_RATE,
    TARGET_PEAKS,
    PeakBuilder,
    Waveform,
    WaveformCache,
    compute_waveform,
    samples_per_peak,
)

QUIET_THEN_LOUD = (
    "sine=frequency=440:duration=2,volume=0.2[a];sine=frequency=440:duration=2,volume=4[b];"
    "[a][b]concat=n=2:v=0:a=1[out0]"
)
"""2 s at a level of 0.025, then 2 s at 0.5 (lavfi's sine has an amplitude of 1/8)."""

SINE_LEVEL = 0.125
UPMIXED_LEVEL = SINE_LEVEL / math.sqrt(2)
"""Level of the mono sine after ffmpeg spread it over two channels and back."""


def pcm(*samples: int) -> bytes:
    return struct.pack(f"<{len(samples)}h", *samples)


# --- Peaks from PCM ----------------------------------------------------------


def test_peak_is_the_highest_level_of_each_stretch() -> None:
    builder = PeakBuilder(4)

    builder.feed(pcm(0, 100, -200, 50, 16384, 0, 0, 0, -32768, 1, 2, 3))

    assert builder.finish() == (200 / 32768, 0.5, 1.0)


def test_pieces_may_end_anywhere() -> None:
    data = pcm(*range(-3000, 3000, 7))
    whole = PeakBuilder(50)
    whole.feed(data)
    pieces = PeakBuilder(50)

    # Odd sizes: pieces end inside a sample and inside a stretch.
    for first in range(0, len(data), 33):
        pieces.feed(data[first : first + 33])

    assert pieces.finish() == whole.finish()


def test_last_shorter_stretch_counts() -> None:
    builder = PeakBuilder(4)

    builder.feed(pcm(1, 2, 3, 4, 0, -8192))

    assert builder.finish() == (4 / 32768, 0.25)
    assert PeakBuilder(4).finish() == ()


def test_samples_per_peak_follows_the_duration() -> None:
    assert samples_per_peak(240) == 240 * SAMPLE_RATE // TARGET_PEAKS == 480
    assert samples_per_peak(36000) == 72000
    # Short files get fewer peaks instead of ever shorter stretches.
    assert samples_per_peak(2) == samples_per_peak(None) == MIN_SAMPLES_PER_PEAK
    assert samples_per_peak(float("nan")) == samples_per_peak(0) == MIN_SAMPLES_PER_PEAK


def test_bars_take_the_highest_peak_of_their_part() -> None:
    shape = Waveform(peaks=(0.1, 0.9, 0.2, 0.3, 0.0, 0.5), seconds_per_peak=0.5)

    assert shape.duration == 3.0
    assert shape.bars(3) == [0.9, 0.3, 0.5]
    assert shape.bars(1) == [0.9]
    assert shape.bars(6) == list(shape.peaks)
    # More bars than peaks: peaks repeat, none is lost.
    assert shape.bars(12) == [0.1, 0.1, 0.9, 0.9, 0.2, 0.2, 0.3, 0.3, 0.0, 0.0, 0.5, 0.5]
    assert shape.bars(0) == []
    assert Waveform(peaks=(), seconds_per_peak=0.5).bars(2) == [0.0, 0.0]


# --- Peaks of test signals ---------------------------------------------------


@pytest.mark.ffmpeg
def test_steady_tone_gives_even_peaks(make_audio: Callable[..., Path]) -> None:
    source = make_audio("Ton Ü.wav", duration=2.0, channels=1)

    shape = compute_waveform(source)

    assert shape.duration == pytest.approx(2.0, abs=0.01)
    assert shape.seconds_per_peak == MIN_SAMPLES_PER_PEAK / SAMPLE_RATE
    assert len(shape.peaks) == 400
    assert min(shape.peaks) == pytest.approx(SINE_LEVEL, abs=0.01)
    assert max(shape.peaks) == pytest.approx(SINE_LEVEL, abs=0.01)


@pytest.mark.ffmpeg
def test_quiet_and_loud_parts_show(make_audio: Callable[..., Path]) -> None:
    source = make_audio("Leise dann laut.flac", lavfi=QUIET_THEN_LOUD, channels=1)

    quiet, loud = compute_waveform(source).bars(2)
    bars = compute_waveform(source).bars(8)

    assert quiet == pytest.approx(0.025, abs=0.005)
    assert loud == pytest.approx(0.5, abs=0.02)
    assert compute_waveform(source).bars(1) == [loud], "a bar shows the highest peak inside it"
    assert bars[:3] == pytest.approx([0.025] * 3, abs=0.005)
    assert bars[5:] == pytest.approx([0.5] * 3, abs=0.02)


@pytest.mark.ffmpeg
def test_silence_gives_flat_peaks(make_audio: Callable[..., Path]) -> None:
    source = make_audio("Stille.wav", lavfi="anullsrc=r=44100:cl=stereo:d=1")

    shape = compute_waveform(source)

    assert len(shape.peaks) == 200
    assert set(shape.peaks) == {0.0}


@pytest.mark.ffmpeg
def test_long_file_is_reduced_to_the_target_number_of_peaks(
    make_audio: Callable[..., Path],
) -> None:
    source = make_audio("Lang.wav", duration=120.0, sample_rate=8000, channels=1)

    shape = compute_waveform(source)

    assert len(shape.peaks) == TARGET_PEAKS
    assert shape.seconds_per_peak == pytest.approx(0.03)
    assert shape.duration == pytest.approx(120.0, abs=0.05)


@pytest.mark.ffmpeg
def test_video_and_compressed_sources(
    make_video: Callable[..., Path], make_audio: Callable[..., Path]
) -> None:
    for source in (make_video("Film Ü.mp4", duration=1.0), make_audio("Lied.mp3", duration=1.0)):
        shape = compute_waveform(source)

        assert shape.duration == pytest.approx(1.0, abs=0.1), source.name
        middle = shape.peaks[len(shape.peaks) // 4 : -len(shape.peaks) // 4]
        assert min(middle) == pytest.approx(UPMIXED_LEVEL, abs=0.02), source.name
        assert max(middle) == pytest.approx(UPMIXED_LEVEL, abs=0.02), source.name


@pytest.mark.ffmpeg
def test_file_without_audio_fails(make_video: Callable[..., Path]) -> None:
    with pytest.raises(ConversionError, match="enthält keine Tonspur"):
        compute_waveform(make_video("Stumm.mp4", duration=1.0, audio=False))


@pytest.mark.ffmpeg
def test_cancelled_before_the_start(make_audio: Callable[..., Path]) -> None:
    cancel = threading.Event()
    cancel.set()

    with pytest.raises(CancelledError):
        compute_waveform(make_audio(duration=1.0), cancel=cancel)


# --- Cache -------------------------------------------------------------------


@pytest.fixture
def decodes(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Sources ffmpeg was actually started for."""
    started: list[Path] = []
    real = waveform.pipe_ffmpeg

    def counting(args: list[str | Path], **kwargs: object) -> object:
        started.append(Path(args[1]))
        return real(args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(waveform, "pipe_ffmpeg", counting)
    return started


@pytest.mark.ffmpeg
def test_cache_computes_each_file_once(
    make_audio: Callable[..., Path], decodes: list[Path]
) -> None:
    first = make_audio("Eins.wav", duration=1.0)
    second = make_audio("Zwei.wav", duration=0.5)
    cache = WaveformCache()
    assert cache.get(first) is None

    shape = cache.load(first)

    assert cache.load(first) is shape
    assert cache.get(first) is shape
    # The same file under another spelling of its path.
    assert cache.load(first.parent / "." / first.name) is shape
    assert decodes == [first]

    assert cache.load(second).duration == pytest.approx(0.5, abs=0.01)
    assert decodes == [first, second]
    assert len(cache) == 2


@pytest.mark.ffmpeg
def test_cache_notices_a_changed_file(make_audio: Callable[..., Path], decodes: list[Path]) -> None:
    source = make_audio("Lied.wav", duration=1.0)
    cache = WaveformCache()
    before = cache.load(source)

    make_audio("Lied.wav", duration=2.0)
    stat = source.stat()
    os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
    after = cache.load(source)

    assert len(decodes) == 2
    assert (before.duration, after.duration) == pytest.approx((1.0, 2.0), abs=0.01)
    assert cache.get(source) is after


@pytest.mark.ffmpeg
def test_cache_drops_the_file_unused_longest(make_audio: Callable[..., Path]) -> None:
    files = [make_audio(f"Lied {number}.wav", duration=0.2) for number in range(3)]
    cache = WaveformCache(max_entries=2)

    cache.load(files[0])
    cache.load(files[1])
    cache.get(files[0])  # used again: the second is the oldest now
    cache.load(files[2])

    assert len(cache) == 2
    assert cache.get(files[1]) is None
    assert cache.get(files[0]) is not None and cache.get(files[2]) is not None

    cache.clear()
    assert len(cache) == 0


@pytest.mark.ffmpeg
def test_failed_and_cancelled_runs_are_not_cached(
    make_audio: Callable[..., Path], tmp_path: Path
) -> None:
    cache = WaveformCache()
    cancel = threading.Event()
    cancel.set()
    source = make_audio(duration=1.0)

    with pytest.raises(CancelledError):
        cache.load(source, cancel=cancel)
    assert cache.get(source) is None
    assert cache.get(tmp_path / "fehlt.wav") is None

    assert cache.load(source).duration == pytest.approx(1.0, abs=0.01)


def test_default_cache_is_shared() -> None:
    assert waveform.default_cache() is waveform.default_cache()
