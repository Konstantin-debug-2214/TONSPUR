import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tonspur.core import convert as convert_module
from tonspur.core.convert import convert, reserve_unique_path, target_path
from tonspur.core.errors import (
    CancelledError,
    ConversionError,
    FfmpegError,
    ProbeError,
    SettingsError,
)
from tonspur.core.ffmpeg import Progress
from tonspur.core.formats import FORMATS, AudioFormat
from tonspur.core.probe import probe

EXPECTED_CODEC = {
    AudioFormat.MP3: "mp3",
    AudioFormat.M4A: "aac",
    AudioFormat.OGG: "vorbis",
    AudioFormat.WAV: "pcm_s16le",
    AudioFormat.FLAC: "flac",
}

SOURCE_SUFFIXES = [".wav", ".mp3", ".m4a", ".ogg", ".flac"]


def convert_file(source: Path, fmt: AudioFormat, **kwargs: Any) -> Path:
    """convert() for cases that must produce a file without notices."""
    result = convert(source, fmt, **kwargs)
    assert result.output is not None
    assert result.notices == ()
    return result.output


# --- Paths and name conflicts (no ffmpeg needed) -----------------------------


def test_target_path_next_to_source_or_in_out_dir(tmp_path: Path) -> None:
    source = tmp_path / "Ordner" / "Lied Ä.wav"
    assert target_path(source, AudioFormat.MP3) == tmp_path / "Ordner" / "Lied Ä.mp3"
    assert target_path(source, AudioFormat.FLAC, tmp_path / "Aus") == (
        tmp_path / "Aus" / "Lied Ä.flac"
    )


def test_reserve_unique_path_appends_numbers(tmp_path: Path) -> None:
    wanted = tmp_path / "Song.mp3"
    wanted.write_bytes(b"original")

    first = reserve_unique_path(wanted)
    second = reserve_unique_path(wanted)

    assert first == tmp_path / "Song (1).mp3"
    assert second == tmp_path / "Song (2).mp3"
    assert first.is_file() and second.is_file()
    assert wanted.read_bytes() == b"original"


def test_reserve_unique_path_uses_free_name_directly(tmp_path: Path) -> None:
    assert reserve_unique_path(tmp_path / "frei.wav") == tmp_path / "frei.wav"


def test_invalid_quality_fails_before_anything_happens(tmp_path: Path) -> None:
    with pytest.raises(SettingsError):
        convert(tmp_path / "egal.wav", AudioFormat.WAV, quality=320)
    with pytest.raises(SettingsError):
        convert(tmp_path / "egal.wav", AudioFormat.MP3, quality=100)
    assert list(tmp_path.iterdir()) == []


def test_missing_source_raises_probe_error(tmp_path: Path) -> None:
    with pytest.raises(ProbeError):
        convert(tmp_path / "fehlt.wav", AudioFormat.MP3)


# --- Format matrix -----------------------------------------------------------


@pytest.mark.ffmpeg
@pytest.mark.parametrize("fmt", list(AudioFormat))
@pytest.mark.parametrize("suffix", SOURCE_SUFFIXES)
def test_format_matrix(make_audio: Callable[..., Path], suffix: str, fmt: AudioFormat) -> None:
    source = make_audio(f"Quelle Ä{suffix}", duration=2.0, sample_rate=44100)

    result = convert_file(source, fmt)

    assert result.suffix == FORMATS[fmt].extension
    assert result.parent == source.parent
    if suffix == FORMATS[fmt].extension:
        assert result.name == f"Quelle Ä (1){suffix}", "the source must not be overwritten"
    else:
        assert result.name == f"Quelle Ä{FORMATS[fmt].extension}"
    info = probe(result)
    assert info.audio is not None
    assert info.audio.codec == EXPECTED_CODEC[fmt]
    assert info.audio.channels == 2
    assert info.audio.sample_rate == 44100
    assert info.duration == pytest.approx(2.0, abs=0.1)
    assert not info.has_video


@pytest.mark.ffmpeg
@pytest.mark.parametrize("quality", [128, 192, 320])
def test_mp3_bitrate_follows_quality(make_audio: Callable[..., Path], quality: int) -> None:
    result = convert_file(make_audio(), AudioFormat.MP3, quality=quality)

    info = probe(result)
    assert info.audio is not None
    assert info.audio.bit_rate == quality * 1000


@pytest.mark.ffmpeg
@pytest.mark.parametrize("fmt", [AudioFormat.MP3, AudioFormat.M4A, AudioFormat.OGG])
@pytest.mark.parametrize("quality", [128, 192, 320])
def test_lossy_mono_works_at_every_quality(
    make_audio: Callable[..., Path], fmt: AudioFormat, quality: int
) -> None:
    result = convert_file(make_audio("Mono.wav", channels=1), fmt, quality=quality)

    info = probe(result)
    assert info.audio is not None and info.audio.channels == 1


@pytest.mark.ffmpeg
def test_surround_to_mp3_is_downmixed(make_audio: Callable[..., Path]) -> None:
    result = convert_file(make_audio("Surround.wav", channels=6), AudioFormat.MP3)

    info = probe(result)
    assert info.audio is not None and info.audio.channels == 2


@pytest.mark.ffmpeg
@pytest.mark.parametrize("fmt", [AudioFormat.WAV, AudioFormat.FLAC])
def test_lossless_keeps_24_bit(make_audio: Callable[..., Path], fmt: AudioFormat) -> None:
    source = make_audio("Hochaufgelöst.wav", codec_args=["-c:a", "pcm_s24le"])

    result = convert_file(source, fmt, out_dir=source.parent / "Ausgabe")

    info = probe(result)
    assert info.audio is not None and info.audio.bits_per_sample == 24


@pytest.mark.ffmpeg
def test_flac_from_lossy_source_is_16_bit(make_audio: Callable[..., Path]) -> None:
    result = convert_file(make_audio("Verlustbehaftet.mp3"), AudioFormat.FLAC)

    info = probe(result)
    assert info.audio is not None and info.audio.bits_per_sample == 16


# --- Video extraction --------------------------------------------------------


@pytest.mark.ffmpeg
@pytest.mark.parametrize("fmt", list(AudioFormat))
def test_extract_audio_from_video(make_video: Callable[..., Path], fmt: AudioFormat) -> None:
    video = make_video("Urlaub Ü.mp4", duration=2.0)

    result = convert_file(video, fmt)

    assert result.name == f"Urlaub Ü{FORMATS[fmt].extension}"
    info = probe(result)
    assert not info.has_video
    assert info.audio is not None and info.audio.codec == EXPECTED_CODEC[fmt]
    assert info.duration == pytest.approx(2.0, abs=0.15)


@pytest.mark.ffmpeg
def test_video_without_audio_raises(make_video: Callable[..., Path]) -> None:
    video = make_video("Stumm.mp4", audio=False)

    with pytest.raises(ConversionError, match="keine Tonspur"):
        convert(video, AudioFormat.MP3)
    assert sorted(p.name for p in video.parent.iterdir()) == ["Stumm.mp4"]


# --- Name conflicts, output folder, progress, cancel, errors -----------------


@pytest.mark.ffmpeg
def test_existing_target_is_never_overwritten(make_audio: Callable[..., Path]) -> None:
    source = make_audio("Song.wav")
    existing = source.with_name("Song.mp3")
    existing.write_bytes(b"do not touch")

    first = convert_file(source, AudioFormat.MP3)
    second = convert_file(source, AudioFormat.MP3)

    assert first.name == "Song (1).mp3"
    assert second.name == "Song (2).mp3"
    assert existing.read_bytes() == b"do not touch"
    assert probe(second).audio is not None


@pytest.mark.ffmpeg
def test_out_dir_is_created(make_audio: Callable[..., Path], tmp_path: Path) -> None:
    out_dir = tmp_path / "Neuer Ordner" / "Ünterordner"

    result = convert_file(make_audio(), AudioFormat.OGG, out_dir=out_dir)

    assert result.parent == out_dir
    assert result.is_file()


@pytest.mark.ffmpeg
def test_progress_is_reported(make_audio: Callable[..., Path]) -> None:
    reports: list[Progress] = []

    convert(make_audio(duration=3.0), AudioFormat.M4A, on_progress=reports.append)

    assert reports and reports[-1].done and reports[-1].fraction == 1.0


@pytest.mark.ffmpeg
def test_cancel_before_start_leaves_no_file(make_audio: Callable[..., Path]) -> None:
    source = make_audio("Abbruch.wav")
    cancel = threading.Event()
    cancel.set()

    with pytest.raises(CancelledError):
        convert(source, AudioFormat.MP3, cancel=cancel)
    assert sorted(p.name for p in source.parent.iterdir()) == ["Abbruch.wav"]


@pytest.mark.ffmpeg
def test_cancel_while_running_removes_output(
    make_audio: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    source = make_audio("Lang.wav", duration=120.0)
    cancel = threading.Event()
    # Throttle ffmpeg to real time so the job is still running when cancelled.
    original_run = convert_module.run_ffmpeg

    def run_realtime(args: list[str | Path], **kwargs: Any) -> object:
        return original_run(["-re", *args], **kwargs)

    monkeypatch.setattr(convert_module, "run_ffmpeg", run_realtime)

    with pytest.raises(CancelledError):
        convert(source, AudioFormat.MP3, cancel=cancel, on_progress=lambda p: cancel.set())
    assert sorted(p.name for p in source.parent.iterdir()) == ["Lang.wav"]


@pytest.mark.ffmpeg
def test_ffmpeg_failure_removes_placeholder(
    make_audio: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    source = make_audio("Fehler.wav")

    def fail(*args: object, **kwargs: object) -> None:
        raise FfmpegError("kaputt", returncode=1)

    monkeypatch.setattr(convert_module, "run_ffmpeg", fail)

    with pytest.raises(FfmpegError):
        convert(source, AudioFormat.MP3)
    assert sorted(p.name for p in source.parent.iterdir()) == ["Fehler.wav"]
