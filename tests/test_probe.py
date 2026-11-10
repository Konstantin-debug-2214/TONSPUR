from collections.abc import Callable
from pathlib import Path

import pytest

from tonspur.core.errors import ProbeError, TonspurError
from tonspur.core.probe import parse_probe_output, probe

# --- parse_probe_output (no ffmpeg needed) -----------------------------------


def test_parse_merges_tags_with_container_first() -> None:
    data = {
        "format": {"format_name": "ogg", "tags": {"TITLE": "Container"}},
        "streams": [
            {
                "index": 0,
                "codec_type": "audio",
                "codec_name": "vorbis",
                "tags": {"TITLE": "Stream", "ARTIST": "Band"},
            }
        ],
    }

    result = parse_probe_output(Path("x.ogg"), data)

    assert result.tags == {"title": "Container", "artist": "Band"}


def test_parse_uses_stream_duration_when_container_has_none() -> None:
    data = {
        "format": {"format_name": "wav"},
        "streams": [{"index": 0, "codec_type": "audio", "duration": "1.5"}],
    }

    assert parse_probe_output(Path("x.wav"), data).duration == 1.5


def test_parse_tolerates_missing_fields() -> None:
    result = parse_probe_output(Path("x"), {})

    assert result.audio is None
    assert result.duration is None
    assert result.cover is None
    assert not result.has_video


# --- probe with real files ---------------------------------------------------


@pytest.mark.ffmpeg
def test_probe_stereo_wav(make_audio: Callable[..., Path]) -> None:
    path = make_audio("Stereo Ä.wav", duration=2.0, sample_rate=48000)

    result = probe(path)

    assert result.path == path
    assert result.duration == pytest.approx(2.0, abs=0.05)
    assert result.audio is not None
    assert result.audio.codec == "pcm_s16le"
    assert result.audio.sample_rate == 48000
    assert result.audio.channels == 2
    assert not result.has_video
    assert result.cover is None


@pytest.mark.ffmpeg
def test_probe_mono(make_audio: Callable[..., Path]) -> None:
    result = probe(make_audio("Mono.flac", channels=1))

    assert result.audio is not None
    assert result.audio.codec == "flac"
    assert result.audio.channels == 1


@pytest.mark.ffmpeg
def test_probe_mp3_tags_and_cover(make_audio: Callable[..., Path]) -> None:
    path = make_audio(
        "Lied mit Cover.mp3", tags={"title": "Grüße", "artist": "Künstlerin"}, cover=True
    )

    result = probe(path)

    assert result.tags["title"] == "Grüße"
    assert result.tags["artist"] == "Künstlerin"
    assert result.cover is not None
    assert result.cover.codec == "png"
    assert (result.cover.width, result.cover.height) == (64, 64)
    assert not result.has_video, "an embedded cover is not a video"
    assert result.audio is not None and result.audio.codec == "mp3"


@pytest.mark.ffmpeg
def test_probe_ogg_reads_stream_tags(make_audio: Callable[..., Path]) -> None:
    result = probe(make_audio("Titel.ogg", tags={"title": "Ogg Titel"}))

    assert result.tags["title"] == "Ogg Titel"
    assert result.audio is not None and result.audio.codec == "vorbis"


@pytest.mark.ffmpeg
def test_probe_video(make_video: Callable[..., Path]) -> None:
    result = probe(make_video(duration=2.0))

    assert result.has_video
    assert result.cover is None
    assert result.audio is not None and result.audio.codec == "aac"
    assert result.duration == pytest.approx(2.0, abs=0.1)


def test_probe_missing_file_raises(tmp_path: Path) -> None:
    missing = tmp_path / "gibt es nicht.mp3"

    with pytest.raises(ProbeError, match="nicht gefunden") as exc_info:
        probe(missing)
    assert exc_info.value.path == missing
    assert isinstance(exc_info.value, TonspurError)


@pytest.mark.ffmpeg
def test_probe_non_media_file_raises(media_dir: Path) -> None:
    text_file = media_dir / "Notiz.txt"
    text_file.write_text("kein Audio", encoding="utf-8")

    with pytest.raises(ProbeError, match="Notiz.txt"):
        probe(text_file)
