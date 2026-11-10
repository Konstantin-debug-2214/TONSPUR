import pytest

from tonspur.core.errors import SettingsError
from tonspur.core.formats import DEFAULT_QUALITY, FORMATS, QUALITY_LEVELS, AudioFormat


def test_all_formats_in_display_order() -> None:
    assert list(FORMATS) == [
        AudioFormat.MP3,
        AudioFormat.M4A,
        AudioFormat.OGG,
        AudioFormat.WAV,
        AudioFormat.FLAC,
    ]
    for fmt, spec in FORMATS.items():
        assert spec.format is fmt
        assert spec.extension == f".{fmt.value}"


def test_lossy_and_lossless() -> None:
    lossless = {fmt for fmt, spec in FORMATS.items() if spec.lossless}
    assert lossless == {AudioFormat.WAV, AudioFormat.FLAC}


@pytest.mark.parametrize("fmt", [AudioFormat.MP3, AudioFormat.M4A, AudioFormat.OGG])
def test_lossy_formats_offer_all_quality_levels(fmt: AudioFormat) -> None:
    spec = FORMATS[fmt]
    assert QUALITY_LEVELS == (128, 192, 320)
    for level in QUALITY_LEVELS:
        assert spec.check_quality(level) == level
        assert "-c:a" in spec.encoder_args(level)
    assert spec.check_quality(None) == DEFAULT_QUALITY == 320


def test_bitrate_args_for_mp3_and_m4a() -> None:
    assert FORMATS[AudioFormat.MP3].encoder_args(192) == ["-c:a", "libmp3lame", "-b:a", "192k"]
    assert FORMATS[AudioFormat.M4A].encoder_args(128) == ["-c:a", "aac", "-b:a", "128k"]


def test_ogg_uses_vorbis_quality_levels() -> None:
    spec = FORMATS[AudioFormat.OGG]
    assert spec.encoder_args(128) == ["-c:a", "libvorbis", "-q:a", "4"]
    assert spec.encoder_args(320) == ["-c:a", "libvorbis", "-q:a", "9"]


@pytest.mark.parametrize("quality", [0, 64, 256])
def test_unknown_quality_is_rejected(quality: int) -> None:
    with pytest.raises(SettingsError, match="128, 192, 320"):
        FORMATS[AudioFormat.MP3].check_quality(quality)


@pytest.mark.parametrize("fmt", [AudioFormat.WAV, AudioFormat.FLAC])
def test_lossless_formats_have_no_quality(fmt: AudioFormat) -> None:
    spec = FORMATS[fmt]
    assert spec.check_quality(None) is None
    with pytest.raises(SettingsError, match="verlustfrei"):
        spec.check_quality(320)


@pytest.mark.parametrize(
    ("source_bits", "expected"),
    [(None, "pcm_s16le"), (16, "pcm_s16le"), (24, "pcm_s24le"), (32, "pcm_s24le")],
)
def test_wav_keeps_high_resolution(source_bits: int | None, expected: str) -> None:
    assert FORMATS[AudioFormat.WAV].encoder_args(None, source_bits) == ["-c:a", expected]


def test_flac_sample_format_follows_source() -> None:
    spec = FORMATS[AudioFormat.FLAC]
    assert spec.encoder_args(None, None)[-1] == "s16"
    assert spec.encoder_args(None, 24)[-1] == "s32"
