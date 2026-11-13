"""Phase 6: the preview is what the export will sound like."""

import struct
import threading
import wave
from array import array
from collections.abc import Callable
from pathlib import Path

import pytest

from tonspur.core.convert import convert
from tonspur.core.errors import CancelledError, ConversionError, SettingsError
from tonspur.core.ffmpeg import Progress
from tonspur.core.formats import AudioFormat
from tonspur.core.normalize import TARGET_LUFS, measure
from tonspur.core.preview import Preview, apply_gain, render_preview
from tonspur.core.probe import probe

CENTRE_AND_LEFT = (
    "sine=frequency=440:duration=3[c];sine=frequency=1000:duration=3[s];"
    "[c][s]amerge=inputs=2,pan=stereo|c0=c0+c1|c1=c0[out0]"
)
"""440 Hz in the centre (both channels) plus 1000 Hz only on the left."""


def pcm(*samples: int) -> bytes:
    return struct.pack(f"<{len(samples)}h", *samples)


def samples_of(data: bytes) -> array[int]:
    samples = array("h")
    samples.frombytes(data)
    return samples


def frequency(preview: Preview, *, offset: float = 0.2, length: float = 1.0) -> float:
    """Frequency of a pure tone in the first channel, from its upward zero crossings."""
    channel = samples_of(preview.path.read_bytes())[:: preview.channels]
    part = channel[
        round(offset * preview.sample_rate) : round((offset + length) * preview.sample_rate)
    ]
    crossings = sum(1 for a, b in zip(part, part[1:], strict=False) if a < 0 <= b)
    return crossings / (len(part) / preview.sample_rate)


def wav_frames(path: Path) -> bytes:
    with wave.open(str(path), "rb") as reader:
        assert reader.getsampwidth() == 2
        return reader.readframes(reader.getnframes())


# --- Gain --------------------------------------------------------------------


def test_gain_scales_samples() -> None:
    data = pcm(0, 1000, -1000, 16383, -16384, 5)

    assert apply_gain(data, 20.0) == pcm(0, 10000, -10000, 32767, -32768, 50)
    assert samples_of(apply_gain(data, -6.02)).tolist() == [0, 500, -500, 8192, -8193, 3]
    assert apply_gain(data, 0.0) is data
    assert apply_gain(b"", 3.0) == b""


def test_gain_clips_at_full_scale() -> None:
    assert apply_gain(pcm(30000, -30000, 32767, -32768), 6.0) == pcm(32767, -32768, 32767, -32768)


def test_gain_ignores_half_a_sample_at_the_end() -> None:
    assert apply_gain(pcm(100, 200) + b"\x01", 20.0) == pcm(1000, 2000)


# --- Positions ---------------------------------------------------------------


def test_preview_and_source_positions(tmp_path: Path) -> None:
    preview = Preview(
        path=tmp_path / "x.pcm", sample_rate=1000, channels=2, frames=4000, start=10.0, tempo=2.0
    )

    assert (preview.duration, preview.bytes_per_frame) == (4.0, 4)
    assert preview.source_time(0) == 10.0
    assert preview.source_time(1.5) == 13.0
    assert preview.preview_time(13.0) == 1.5
    # Positions outside the trimmed part end up at its edges.
    assert preview.preview_time(3.0) == 0.0
    assert preview.preview_time(60.0) == 4.0


# --- Rendering ---------------------------------------------------------------


@pytest.mark.ffmpeg
def test_unedited_preview_is_the_source(make_audio: Callable[..., Path], tmp_path: Path) -> None:
    source = make_audio("Lied Ü.wav", duration=1.0)
    target = tmp_path / "Vorschau ä.pcm"
    reports: list[Progress] = []

    preview = render_preview(source, target, on_progress=reports.append)

    assert preview.path == target
    assert (preview.sample_rate, preview.channels, preview.frames) == (44100, 2, 44100)
    assert (preview.start, preview.tempo, preview.gain_db, preview.notices) == (0.0, 1.0, 0.0, ())
    assert target.read_bytes() == wav_frames(source)
    assert reports[-1].done


@pytest.mark.ffmpeg
@pytest.mark.parametrize(("tempo", "pitch"), [(1.25, 550), (0.8, 352)])
def test_preview_equals_export_with_tape_effect_and_trim(
    make_audio: Callable[..., Path], tmp_path: Path, tempo: float, pitch: int
) -> None:
    source = make_audio(duration=4.0)
    edits = {"start": 0.5, "end": 3.5, "tempo": tempo}

    preview = render_preview(source, tmp_path / "v.pcm", **edits)  # type: ignore[arg-type]
    exported = convert(source, AudioFormat.WAV, out_dir=tmp_path / "out", **edits).output  # type: ignore[arg-type]

    assert exported is not None
    info = probe(exported)
    assert info.duration is not None
    # Same length and same pitch: speed and pitch changed together, as in the export.
    assert preview.duration == pytest.approx(3.0 / tempo, abs=0.01)
    assert preview.duration == pytest.approx(info.duration, abs=0.001)
    assert frequency(preview) == pytest.approx(pitch, abs=2)
    assert (preview.start, preview.tempo) == (0.5, tempo)
    # Not just alike: sample for sample what the export writes.
    assert preview.path.read_bytes() == wav_frames(exported)


@pytest.mark.ffmpeg
def test_preview_matches_a_compressed_export(
    make_audio: Callable[..., Path], tmp_path: Path
) -> None:
    source = make_audio("Lied.mp3", duration=3.0)

    preview = render_preview(source, tmp_path / "v.pcm", end=2.0, tempo=2.0)
    exported = convert(source, AudioFormat.OGG, out_dir=tmp_path / "out", end=2.0, tempo=2.0).output

    assert exported is not None
    duration = probe(exported).duration
    assert duration is not None
    assert preview.duration == pytest.approx(1.0, abs=0.02)
    assert preview.duration == pytest.approx(duration, abs=0.02)
    assert frequency(preview, length=0.6) == pytest.approx(880, abs=3)


@pytest.mark.ffmpeg
def test_normalisation_is_only_a_gain(make_audio: Callable[..., Path], tmp_path: Path) -> None:
    source = make_audio(duration=4.0)
    plain = render_preview(source, tmp_path / "ohne.pcm", tempo=1.25)

    preview = render_preview(source, tmp_path / "mit.pcm", tempo=1.25, normalize=True)
    exported = convert(
        source, AudioFormat.WAV, out_dir=tmp_path / "out", tempo=1.25, normalize=True
    ).output

    assert exported is not None
    # The PCM is not touched; the gain is what the export applied.
    assert preview.path.read_bytes() == plain.path.read_bytes()
    assert preview.notices == ()
    assert preview.gain_db == pytest.approx(
        TARGET_LUFS - measure(plain_wav(source, tmp_path)).integrated, abs=0.05
    )
    played = samples_of(apply_gain(preview.path.read_bytes(), preview.gain_db))
    written = samples_of(wav_frames(exported))
    assert len(played) == len(written)
    assert max(abs(a - b) for a, b in zip(played, written, strict=True)) <= 2


def plain_wav(source: Path, tmp_path: Path) -> Path:
    """The export with the tape effect but without normalisation, to measure it."""
    result = convert(source, AudioFormat.WAV, out_dir=tmp_path / "plain", tempo=1.25)
    assert result.output is not None
    return result.output


@pytest.mark.ffmpeg
def test_silence_keeps_its_level(make_audio: Callable[..., Path], tmp_path: Path) -> None:
    source = make_audio("Stille.wav", lavfi="anullsrc=r=44100:cl=stereo:d=1")

    preview = render_preview(source, tmp_path / "v.pcm", normalize=True)

    assert preview.gain_db == 0.0
    assert preview.notices == (
        "Stille.wav ist nach der Bearbeitung zu leise zum Normalisieren, "
        "die Lautstärke bleibt unverändert.",
    )


@pytest.mark.ffmpeg
def test_vocal_removal_is_in_the_preview(make_audio: Callable[..., Path], tmp_path: Path) -> None:
    source = make_audio("Stereo.wav", lavfi=CENTRE_AND_LEFT)

    preview = render_preview(source, tmp_path / "v.pcm", remove_vocals=True)

    # The centre (440 Hz) is gone, what was only on the left (1000 Hz) stays.
    assert frequency(preview) == pytest.approx(1000, abs=2)
    assert preview.channels == 2


@pytest.mark.ffmpeg
def test_mono_source_is_previewed_without_vocal_removal(
    make_audio: Callable[..., Path], tmp_path: Path
) -> None:
    source = make_audio("Mono.wav", duration=1.0, channels=1)
    plain = render_preview(source, tmp_path / "ohne.pcm")

    preview = render_preview(source, tmp_path / "v.pcm", remove_vocals=True)
    exported = convert(source, AudioFormat.WAV, out_dir=tmp_path / "out", remove_vocals=True)

    assert (
        preview.notices
        == exported.notices
        == ("Mono: Gesang entfernen nicht möglich, Mono.wav ohne Effekt konvertiert.",)
    )
    assert preview.channels == 1
    assert preview.path.read_bytes() == plain.path.read_bytes() == wav_frames(exported.output)


@pytest.mark.ffmpeg
def test_mono_stays_mono_and_surround_becomes_stereo(
    make_audio: Callable[..., Path], tmp_path: Path
) -> None:
    mono = render_preview(
        make_audio("Mono.wav", duration=1.0, channels=1, sample_rate=22050), tmp_path / "m.pcm"
    )
    surround = render_preview(make_audio("Raum.flac", duration=1.0, channels=6), tmp_path / "s.pcm")

    assert (mono.channels, mono.sample_rate, mono.frames) == (1, 22050, 22050)
    assert (surround.channels, surround.frames) == (2, 44100)
    assert frequency(surround, length=0.6) == pytest.approx(440, abs=2)


@pytest.mark.ffmpeg
def test_video_source(make_video: Callable[..., Path], tmp_path: Path) -> None:
    preview = render_preview(make_video(duration=2.0), tmp_path / "v.pcm", start=0.5)

    assert preview.duration == pytest.approx(1.5, abs=0.1)
    assert frequency(preview, length=0.8) == pytest.approx(440, abs=3)


@pytest.mark.ffmpeg
def test_invalid_settings_and_missing_audio(
    make_audio: Callable[..., Path], make_video: Callable[..., Path], tmp_path: Path
) -> None:
    source = make_audio(duration=1.0)
    target = tmp_path / "v.pcm"

    with pytest.raises(SettingsError, match="Tempo"):
        render_preview(source, target, tempo=3.0)
    with pytest.raises(SettingsError, match="hinter dem Ende"):
        render_preview(source, target, start=5.0)
    with pytest.raises(ConversionError, match="enthält keine Tonspur"):
        render_preview(make_video("Stumm.mp4", duration=1.0, audio=False), target)

    assert not target.exists()


@pytest.mark.ffmpeg
def test_cancel_removes_the_unfinished_preview(
    make_audio: Callable[..., Path], tmp_path: Path
) -> None:
    source = make_audio("Lang.wav", duration=900.0)
    target = tmp_path / "v.pcm"
    cancel = threading.Event()

    with pytest.raises(CancelledError):
        render_preview(
            source,
            target,
            tempo=0.5,
            normalize=True,
            on_progress=lambda progress: cancel.set(),
            cancel=cancel,
        )

    assert not target.exists()
