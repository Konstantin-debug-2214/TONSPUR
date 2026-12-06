"""Target formats and quality levels as data."""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from tonspur.core.errors import SettingsError
from tonspur.core.i18n import Message


class AudioFormat(StrEnum):
    MP3 = "mp3"
    M4A = "m4a"
    OGG = "ogg"
    WAV = "wav"
    FLAC = "flac"


QUALITY_LEVELS: tuple[int, ...] = (128, 192, 320)
"""Quality levels of the lossy formats in kbit/s."""

DEFAULT_QUALITY = 320
"""Preselected quality, as in docs/design (Reiter Export)."""


@dataclass(frozen=True)
class LossyEncoding:
    quality_args: Mapping[int, tuple[str, ...]]
    """Encoder arguments per quality level in kbit/s."""


@dataclass(frozen=True)
class LosslessEncoding:
    args_16bit: tuple[str, ...]
    args_24bit: tuple[str, ...]
    """Used when the source has more than 16 bits, so no resolution is lost."""


@dataclass(frozen=True)
class FormatSpec:
    format: AudioFormat
    label: str
    extension: str
    container: str
    """ffmpeg muxer name (``-f``)."""
    encoding: LossyEncoding | LosslessEncoding
    muxer_args: tuple[str, ...] = ()

    @property
    def lossless(self) -> bool:
        return isinstance(self.encoding, LosslessEncoding)

    def check_quality(self, quality: int | None) -> int | None:
        """Return the effective quality: the default for lossy formats, None for lossless.

        Raises SettingsError for an unknown level or a level on a lossless format.
        """
        if isinstance(self.encoding, LosslessEncoding):
            if quality is not None:
                raise SettingsError(
                    Message(
                        "{format} ist verlustfrei und hat keine Qualitätsstufe.", format=self.label
                    )
                )
            return None
        if quality is None:
            return DEFAULT_QUALITY
        if quality not in self.encoding.quality_args:
            levels = ", ".join(str(level) for level in QUALITY_LEVELS)
            raise SettingsError(
                Message(
                    "Qualität {quality} kbit/s gibt es nicht. Möglich sind {levels} kbit/s.",
                    quality=quality,
                    levels=levels,
                )
            )
        return quality

    def encoder_args(self, quality: int | None, source_bits: int | None = None) -> list[str]:
        """ffmpeg arguments for codec and quality.

        ``source_bits`` is the bit depth of the source; lossless targets keep
        more than 16 bits instead of truncating them.
        """
        effective = self.check_quality(quality)
        if isinstance(self.encoding, LosslessEncoding):
            high_resolution = source_bits is not None and source_bits > 16
            args = self.encoding.args_24bit if high_resolution else self.encoding.args_16bit
            return list(args)
        assert effective is not None
        return list(self.encoding.quality_args[effective])


def _bitrate_args(codec: str) -> LossyEncoding:
    return LossyEncoding({level: ("-c:a", codec, "-b:a", f"{level}k") for level in QUALITY_LEVELS})


FORMATS: Mapping[AudioFormat, FormatSpec] = MappingProxyType(
    {
        AudioFormat.MP3: FormatSpec(
            format=AudioFormat.MP3,
            label="MP3",
            extension=".mp3",
            container="mp3",
            encoding=_bitrate_args("libmp3lame"),
            # ID3v2.3 is read by more players (including Windows Explorer) than v2.4.
            muxer_args=("-id3v2_version", "3"),
        ),
        AudioFormat.M4A: FormatSpec(
            format=AudioFormat.M4A,
            label="M4A",
            extension=".m4a",
            container="ipod",
            encoding=_bitrate_args("aac"),
        ),
        AudioFormat.OGG: FormatSpec(
            format=AudioFormat.OGG,
            label="OGG",
            extension=".ogg",
            container="ogg",
            # Vorbis quality levels with the nominal stereo bitrates 128/192/320 kbit/s.
            # A fixed -b:a fails for mono sources above roughly 240 kbit/s.
            encoding=LossyEncoding(
                {
                    128: ("-c:a", "libvorbis", "-q:a", "4"),
                    192: ("-c:a", "libvorbis", "-q:a", "6"),
                    320: ("-c:a", "libvorbis", "-q:a", "9"),
                }
            ),
        ),
        AudioFormat.WAV: FormatSpec(
            format=AudioFormat.WAV,
            label="WAV",
            extension=".wav",
            container="wav",
            encoding=LosslessEncoding(
                args_16bit=("-c:a", "pcm_s16le"),
                args_24bit=("-c:a", "pcm_s24le"),
            ),
        ),
        AudioFormat.FLAC: FormatSpec(
            format=AudioFormat.FLAC,
            label="FLAC",
            extension=".flac",
            container="flac",
            # Without -sample_fmt ffmpeg writes 24-bit FLAC even from lossy sources.
            encoding=LosslessEncoding(
                args_16bit=("-c:a", "flac", "-sample_fmt", "s16"),
                args_24bit=("-c:a", "flac", "-sample_fmt", "s32"),
            ),
        ),
    }
)
"""All target formats in display order: lossy first, then lossless."""


INPUT_EXTENSIONS: frozenset[str] = frozenset(
    {
        # audio
        ".mp3", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wav", ".flac",
        ".wma", ".aif", ".aiff", ".mka", ".ac3",
        # video
        ".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".wmv", ".flv",
        ".mpg", ".mpeg", ".ts", ".3gp",
    }
)  # fmt: skip
"""File extensions picked up when a whole folder is added (lowercase, with dot)."""
