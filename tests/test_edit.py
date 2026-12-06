"""Phase 3: trim, tape effect, vocal removal, normalisation, alone and combined."""

import array
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from tonspur.core.convert import (
    VOCAL_REMOVAL_FILTER,
    ConvertResult,
    build_filters,
    check_edit,
    convert,
    expected_duration,
    resolve_trim,
    semitones,
    vocal_removal_notice,
)
from tonspur.core.errors import FfmpegError, SettingsError
from tonspur.core.ffmpeg import Progress, find_binary, run_ffmpeg
from tonspur.core.formats import AudioFormat
from tonspur.core.normalize import (
    TARGET_LUFS,
    TARGET_TRUE_PEAK,
    LoudnessMeasurement,
    limit_notice,
    measure,
    parse_measurement,
    plan_gain,
)
from tonspur.core.probe import probe

# Stereo test signals (5 s unless noted).
CENTRE_AND_LEFT = (
    "sine=frequency=440:duration=6[c];sine=frequency=1000:duration=6[s];"
    "[c][s]amerge=inputs=2,pan=stereo|c0=c0+c1|c1=c0[out0]"
)
"""440 Hz in the centre (both channels) plus 1000 Hz only on the left."""

LOW_THEN_HIGH = (
    "sine=frequency=440:duration=2[a];sine=frequency=880:duration=2[b];"
    "[a][b]concat=n=2:v=0:a=1[out0]"
)
"""2 s at 440 Hz, then 2 s at 880 Hz."""

QUIET_WITH_PEAKS = (
    "sine=frequency=440:duration=8,volume=0.8[a];"
    r"aevalsrc=0.7*sin(2*PI*2000*t)*lt(mod(t\,1)\,0.01):d=8[b];"
    "[a][b]amix=inputs=2:normalize=0[out0]"
)
"""A quiet tone (about -21 LUFS) with short loud bursts (true peak about -5 dBTP
after the stereo upmix), like a quiet live recording: reaching -14 LUFS would need
+7 dB, the peaks allow only +4 dB."""


# --- Signal analysis helpers -------------------------------------------------


def decode_mono(path: Path, *, offset: float = 0.0, length: float = 1.0) -> array.array[int]:
    command = [
        str(find_binary("ffmpeg")),
        "-v", "error",
        "-ss", f"{offset}",
        "-t", f"{length}",
        "-i", str(path),
        "-ac", "1",
        "-ar", "44100",
        "-f", "s16le",
        "-",
    ]  # fmt: skip
    raw = subprocess.run(command, capture_output=True, check=True).stdout
    samples = array.array("h")
    samples.frombytes(raw)
    if sys.byteorder == "big":
        samples.byteswap()
    return samples


def dominant_frequency(path: Path, *, offset: float = 0.2, length: float = 1.0) -> float:
    """Frequency of a pure tone from its upward zero crossings."""
    samples = decode_mono(path, offset=offset, length=length)
    crossings = sum(1 for a, b in zip(samples, samples[1:], strict=False) if a < 0 <= b)
    return crossings / (len(samples) / 44100)


def max_volume(path: Path) -> float:
    result = run_ffmpeg(["-i", path, "-af", "volumedetect", "-f", "null", "-"], loglevel="info")
    match = re.search(r"max_volume: (-?[\d.]+|-inf) dB", result.stderr)
    assert match, result.stderr
    return float(match.group(1))


def loudness(path: Path) -> LoudnessMeasurement:
    return measure(path)


def written(result: ConvertResult) -> Path:
    assert result.output is not None, result.notices
    return result.output


def duration_of(path: Path) -> float:
    info = probe(path)
    assert info.duration is not None
    return info.duration


# --- Filter chain (no ffmpeg needed) -----------------------------------------


def test_no_edits_no_filters() -> None:
    assert build_filters(sample_rate=44100) == []


def test_filter_order_trim_tape_vocals() -> None:
    filters = build_filters(sample_rate=48000, start=1.5, end=4.0, tempo=1.5, remove_vocals=True)
    assert filters == [
        "atrim=start=1.500000:end=4.000000",
        "asetpts=PTS-STARTPTS",
        "asetrate=72000",
        "aresample=48000",
        VOCAL_REMOVAL_FILTER,
    ]
    assert not any("atempo" in f for f in filters), "the tape effect must change the pitch"


def test_trim_only_end() -> None:
    assert build_filters(sample_rate=44100, end=3.0)[0] == "atrim=end=3.000000"


def test_semitones() -> None:
    assert semitones(2.0) == pytest.approx(12.0)
    assert semitones(0.5) == pytest.approx(-12.0)
    assert semitones(1.0) == 0.0


@pytest.mark.parametrize(
    ("start", "end", "tempo", "message"),
    [
        (None, None, 0.49, "Tempo"),
        (None, None, 2.01, "Tempo"),
        (None, None, float("nan"), "Tempo"),
        (-1.0, None, 1.0, "Startzeit"),
        (2.0, 2.0, 1.0, "Endzeit"),
        (3.0, 1.0, 1.0, "Endzeit"),
        (None, 0.0, 1.0, "Endzeit"),
    ],
)
def test_check_edit_rejects(
    start: float | None, end: float | None, tempo: float, message: str
) -> None:
    with pytest.raises(SettingsError, match=message):
        check_edit(start, end, tempo)


def test_check_edit_accepts_limits() -> None:
    check_edit(None, None, 0.5)
    check_edit(0.0, 1.0, 2.0)


def test_resolve_trim() -> None:
    assert resolve_trim(0.0, None, 10.0, "x") == (None, None)
    assert resolve_trim(2.0, 12.0, 10.0, "x") == (2.0, None), "end beyond the file = to the end"
    assert resolve_trim(2.0, 5.0, None, "x") == (2.0, 5.0)
    with pytest.raises(SettingsError, match=r"00:12 liegt hinter dem Ende von x \(00:10\)"):
        resolve_trim(12.0, None, 10.0, "x")


def test_expected_duration() -> None:
    assert expected_duration(10.0, 2.0, 6.0, 2.0) == 2.0
    assert expected_duration(10.0, None, None, 0.5) == 20.0
    assert expected_duration(None, 1.0, None, 1.0) is None


# --- Trim ----------------------------------------------------------------------


@pytest.mark.ffmpeg
@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [(1.0, 3.0, 2.0), (2.0, None, 3.0), (None, 1.5, 1.5), (1.0, 99.0, 4.0)],
)
def test_trim_duration(
    make_audio: Callable[..., Path],
    start: float | None,
    end: float | None,
    expected: float,
) -> None:
    source = make_audio("Trim.wav", duration=5.0)

    output = written(convert(source, AudioFormat.WAV, start=start, end=end))

    assert duration_of(output) == pytest.approx(expected, abs=0.02)


@pytest.mark.ffmpeg
def test_trim_keeps_the_right_part(make_audio: Callable[..., Path]) -> None:
    source = make_audio("Zwei Töne.wav", lavfi=LOW_THEN_HIGH)

    first = written(convert(source, AudioFormat.WAV, end=2.0))
    second = written(convert(source, AudioFormat.FLAC, start=2.0))

    assert dominant_frequency(first) == pytest.approx(440, rel=0.02)
    assert dominant_frequency(second) == pytest.approx(880, rel=0.02)


@pytest.mark.ffmpeg
def test_trim_start_beyond_end_fails_without_file(make_audio: Callable[..., Path]) -> None:
    source = make_audio("Kurz.wav", duration=2.0)

    with pytest.raises(SettingsError, match="liegt hinter dem Ende"):
        convert(source, AudioFormat.MP3, start=5.0)
    assert sorted(p.name for p in source.parent.iterdir()) == ["Kurz.wav"]


# --- Tape effect ---------------------------------------------------------------


@pytest.mark.ffmpeg
@pytest.mark.parametrize(("tempo", "frequency"), [(2.0, 880), (0.5, 220), (1.25, 550)])
def test_tape_effect_changes_duration_and_pitch(
    make_audio: Callable[..., Path], tempo: float, frequency: float
) -> None:
    source = make_audio("Band.wav", duration=4.0, sample_rate=48000)

    output = written(convert(source, AudioFormat.WAV, tempo=tempo))

    info = probe(output)
    assert info.duration == pytest.approx(4.0 / tempo, abs=0.02)
    assert info.audio is not None and info.audio.sample_rate == 48000
    assert dominant_frequency(output) == pytest.approx(frequency, rel=0.02)


# --- Vocal removal -------------------------------------------------------------


@pytest.mark.ffmpeg
def test_vocal_removal_cancels_the_centre(make_audio: Callable[..., Path]) -> None:
    centre_only = make_audio("Mitte.wav", duration=3.0)  # L == R

    output = written(convert(centre_only, AudioFormat.WAV, remove_vocals=True))

    assert max_volume(output) < -60


@pytest.mark.ffmpeg
def test_vocal_removal_keeps_the_sides(make_audio: Callable[..., Path]) -> None:
    source = make_audio("Mitte und links.wav", lavfi=CENTRE_AND_LEFT)
    assert dominant_frequency(source) != pytest.approx(1000, rel=0.02)

    output = written(convert(source, AudioFormat.FLAC, remove_vocals=True))

    info = probe(output)
    assert info.audio is not None and info.audio.channels == 2
    assert dominant_frequency(output) == pytest.approx(1000, rel=0.02)
    # The side tone (-18 dBFS) is halved by the centre cancellation: about -24 dBFS.
    assert max_volume(output) == pytest.approx(-24, abs=1)


@pytest.mark.ffmpeg
@pytest.mark.parametrize(("channels", "word"), [(1, "Mono"), (6, "6 Kanäle")])
def test_source_that_is_not_stereo_is_converted_without_vocal_removal(
    make_audio: Callable[..., Path], channels: int, word: str
) -> None:
    source = make_audio("Nicht stereo.wav", channels=channels)

    result = convert(source, AudioFormat.FLAC, remove_vocals=True)

    assert result.notices == (
        f"{word}: Gesang entfernen nicht möglich, Nicht stereo.wav ohne Effekt konvertiert.",
    )
    # The file is there and sounds as it did: same channels, same tone, same level.
    output = written(result)
    stream = probe(output).audio
    assert stream is not None and stream.channels == channels
    assert dominant_frequency(output) == pytest.approx(440, rel=0.02)
    assert max_volume(output) == pytest.approx(max_volume(source), abs=0.5)


def test_vocal_removal_notice_without_a_channel_count() -> None:
    assert vocal_removal_notice("Lied.mkv", None) == (
        "Kein Stereo: Gesang entfernen nicht möglich, Lied.mkv ohne Effekt konvertiert."
    )


# --- Normalisation ---------------------------------------------------------------


def test_parse_measurement() -> None:
    stderr = """[Parsed_loudnorm_0 @ 0000]
{
\t"input_i" : "-21.75",
\t"input_tp" : "-18.06",
\t"input_lra" : "3.10",
\t"input_thresh" : "-31.75",
\t"output_i" : "-14.03",
\t"target_offset" : "0.03"
}
"""
    measurement = parse_measurement(stderr)

    assert measurement == LoudnessMeasurement(-21.75, -18.06, 3.10, -31.75, 0.03)
    assert not measurement.is_silent


def test_silence_cannot_be_normalised() -> None:
    silent = LoudnessMeasurement(float("-inf"), float("-inf"), 0.0, -70.0, float("inf"))
    assert silent.is_silent
    with pytest.raises(ValueError):
        plan_gain(silent)


def test_parse_measurement_without_result() -> None:
    with pytest.raises(FfmpegError, match="kein Ergebnis"):
        parse_measurement("nothing here")


def test_gain_reaches_target_when_peaks_allow() -> None:
    plan = plan_gain(LoudnessMeasurement(-21.75, -18.06, 0.0, -31.75, 0.0))

    assert plan.gain_db == pytest.approx(7.75)
    assert plan.resulting_lufs == pytest.approx(TARGET_LUFS)
    assert not plan.limited_by_peak
    assert plan.filter == "volume=7.75dB", "one constant gain, never loudnorm's compressor"


def test_gain_limited_by_peaks() -> None:
    # Quiet recording: -22 LUFS with peaks at -2 dBTP. +8 dB would put the peaks
    # at +6 dBTP, so only +1 dB is possible.
    plan = plan_gain(LoudnessMeasurement(-22.0, -2.0, 5.0, -32.0, 0.0))

    assert plan.gain_db == pytest.approx(1.0)
    assert plan.resulting_lufs == pytest.approx(-21.0)
    assert plan.resulting_true_peak == pytest.approx(TARGET_TRUE_PEAK)
    assert plan.limited_by_peak
    assert limit_notice("Mitschnitt.wav", plan) == (
        "Mitschnitt.wav wurde nur auf −21,0 LUFS angehoben statt −14,0 LUFS, "
        "sonst würde es übersteuern (Spitzen über −1,0 dBTP)."
    )


def test_loud_source_is_turned_down() -> None:
    plan = plan_gain(LoudnessMeasurement(-8.0, 0.5, 6.0, -18.0, 0.0))

    assert plan.gain_db == pytest.approx(-6.0)
    assert plan.resulting_true_peak == pytest.approx(-5.5)
    assert not plan.limited_by_peak


def test_source_with_hot_peaks_is_turned_down_further() -> None:
    plan = plan_gain(LoudnessMeasurement(-15.0, 0.0, 6.0, -25.0, 0.0))

    assert plan.gain_db == pytest.approx(-1.0)
    assert plan.limited_by_peak
    assert "auf −16,0 LUFS eingestellt" in limit_notice("x.wav", plan)


@pytest.mark.ffmpeg
@pytest.mark.parametrize(
    ("fmt", "volume"),
    [
        (AudioFormat.WAV, "-30dB"),
        pytest.param(AudioFormat.WAV, "0dB", marks=pytest.mark.slow),
        pytest.param(AudioFormat.MP3, "-30dB", marks=pytest.mark.slow),
        pytest.param(AudioFormat.MP3, "0dB", marks=pytest.mark.slow),
    ],
)
def test_normalize_reaches_target(
    make_audio: Callable[..., Path], fmt: AudioFormat, volume: str
) -> None:
    source = make_audio(
        "Laut leise.wav",
        lavfi=f"sine=frequency=440:duration=8,volume={volume}[out0]",
    )

    result = convert(source, fmt, normalize=True)

    assert result.notices == ()
    measured = loudness(written(result))
    assert measured.integrated == pytest.approx(TARGET_LUFS, abs=1.0)
    assert measured.true_peak <= TARGET_TRUE_PEAK + 0.5


@pytest.mark.ffmpeg
def test_normalize_is_linear_for_steady_signals(make_audio: Callable[..., Path]) -> None:
    # A steady tone has a loudness range of 0; loudnorm would compress it
    # dynamically even with linear=true. The volume filter shifts everything equally.
    source = make_audio("Gleichmäßig.wav", duration=8.0)
    before = loudness(source)

    after = loudness(written(convert(source, AudioFormat.WAV, normalize=True)))

    gain = after.integrated - before.integrated
    assert after.integrated == pytest.approx(TARGET_LUFS, abs=0.2)
    assert after.true_peak - before.true_peak == pytest.approx(gain, abs=0.2)


@pytest.mark.ffmpeg
def test_peaks_limit_the_gain_without_compression(make_audio: Callable[..., Path]) -> None:
    source = make_audio("Leise mit Spitzen.wav", lavfi=QUIET_WITH_PEAKS)
    before = loudness(source)
    wanted = TARGET_LUFS - before.integrated
    allowed = TARGET_TRUE_PEAK - before.true_peak
    assert wanted > allowed + 2, "precondition: the target is out of reach"

    result = convert(source, AudioFormat.WAV, normalize=True)

    after = loudness(written(result))
    gain = after.integrated - before.integrated
    # The peaks land on the limit instead of exceeding it ...
    assert after.true_peak <= TARGET_TRUE_PEAK + 0.1
    assert gain == pytest.approx(TARGET_TRUE_PEAK - before.true_peak, abs=0.2)
    # ... and the gain is linear: peaks and loudness moved by the same amount.
    assert after.true_peak - before.true_peak == pytest.approx(gain, abs=0.2)
    assert after.integrated < TARGET_LUFS - 2
    # The notice names the loudness that was actually reached.
    (notice,) = result.notices
    match = re.search(r"nur auf (−?\d+,\d) LUFS angehoben", str(notice))
    assert match, notice
    reached = float(match.group(1).replace("−", "-").replace(",", "."))
    assert reached == pytest.approx(after.integrated, abs=0.3)


@pytest.mark.ffmpeg
@pytest.mark.parametrize(
    "fmt",
    [
        AudioFormat.FLAC,
        *(pytest.param(f, marks=pytest.mark.slow) for f in AudioFormat if f != AudioFormat.FLAC),
    ],
)
def test_normalize_short_clip(make_audio: Callable[..., Path], fmt: AudioFormat) -> None:
    # Clips under 3 s once failed as FLAC (loudnorm emitted one oversized frame).
    source = make_audio("Jingle.wav", duration=6.0)

    output = written(convert(source, fmt, start=1.0, end=2.5, normalize=True))

    assert duration_of(output) == pytest.approx(1.5, abs=0.06)
    assert loudness(output).integrated == pytest.approx(TARGET_LUFS, abs=1.0)


@pytest.mark.ffmpeg
def test_normalize_measures_the_edited_signal(make_audio: Callable[..., Path]) -> None:
    # 4 s very quiet, then 4 s loud. Only the quiet part is kept: the loud part
    # must not influence the measurement.
    source = make_audio(
        "Leise dann laut.wav",
        lavfi=(
            "sine=frequency=440:duration=4,volume=-40dB[a];"
            "sine=frequency=440:duration=4[b];[a][b]concat=n=2:v=0:a=1[out0]"
        ),
    )

    output = written(convert(source, AudioFormat.WAV, end=4.0, normalize=True))

    assert loudness(output).integrated == pytest.approx(TARGET_LUFS, abs=1.0)


@pytest.mark.ffmpeg
def test_normalize_silence_gives_notice(make_audio: Callable[..., Path]) -> None:
    source = make_audio("Mitte.wav", duration=4.0)  # vocal removal leaves silence

    result = convert(source, AudioFormat.WAV, remove_vocals=True, normalize=True)

    assert result.output is not None and result.output.is_file()
    assert len(result.notices) == 1 and "zu leise" in result.notices[0]


@pytest.mark.ffmpeg
def test_normalize_progress_covers_both_passes(make_audio: Callable[..., Path]) -> None:
    reports: list[Progress] = []

    convert(make_audio(duration=6.0), AudioFormat.MP3, normalize=True, on_progress=reports.append)

    fractions = [r.fraction for r in reports if r.fraction is not None]
    assert fractions == sorted(fractions)
    assert any(f <= 0.5 for f in fractions) and fractions[-1] == 1.0
    assert [r.done for r in reports].count(True) == 1 and reports[-1].done


# --- All combined ------------------------------------------------------------------


@pytest.mark.ffmpeg
@pytest.mark.parametrize(
    "fmt",
    [
        AudioFormat.WAV,
        *(pytest.param(f, marks=pytest.mark.slow) for f in AudioFormat if f != AudioFormat.WAV),
    ],
)
def test_all_edits_combined(make_audio: Callable[..., Path], fmt: AudioFormat) -> None:
    source = make_audio("Alles kombiniert Ä.wav", lavfi=CENTRE_AND_LEFT)

    output = written(
        convert(
            source,
            fmt,
            start=1.0,
            end=5.0,
            tempo=2.0,
            remove_vocals=True,
            normalize=True,
        )
    )

    # 4 s trimmed, at double speed: 2 s. The centre (440 Hz) is gone, the side
    # tone (1000 Hz) is an octave higher. Loudness is measured after all edits.
    assert duration_of(output) == pytest.approx(2.0, abs=0.06)
    assert dominant_frequency(output, offset=0.2, length=1.0) == pytest.approx(2000, rel=0.02)
    assert loudness(output).integrated == pytest.approx(TARGET_LUFS, abs=1.0)
