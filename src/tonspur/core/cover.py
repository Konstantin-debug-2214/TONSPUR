"""Read and embed cover pictures (JPEG or PNG).

Embedded as ID3 APIC (MP3), FLAC picture block, covr atom (M4A) and
METADATA_BLOCK_PICTURE (Ogg). WAV gets no cover: embed_cover returns a notice
instead. Covers mutagen cannot read, e.g. MKV attachments, are extracted with ffmpeg.
"""

import base64
import binascii
import logging
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mutagen.flac import Picture
from mutagen.id3 import APIC, PictureType
from mutagen.mp4 import MP4Cover

from tonspur.core.errors import CancelledError, FfmpegError, MetadataError, SettingsError
from tonspur.core.ffmpeg import run_ffmpeg
from tonspur.core.i18n import Message, Number
from tonspur.core.metadata import TaggedFile, TagKind, open_tagged
from tonspur.core.probe import ProbeResult

logger = logging.getLogger(__name__)

JPEG = "image/jpeg"
PNG = "image/png"

MAX_COVER_BYTES = 10 * 1024 * 1024
"""Upper limit for an own cover image (a FLAC picture block holds at most 16 MiB)."""

_OGG_PICTURE_KEY = "METADATA_BLOCK_PICTURE"
# Older, non-standard Ogg cover fields; removed when a cover is embedded.
_OGG_LEGACY_KEYS = ("COVERART", "COVERARTMIME")


@dataclass(frozen=True)
class Cover:
    data: bytes
    mime: str
    """JPEG or PNG."""

    def __repr__(self) -> str:
        return f"Cover({self.mime}, {len(self.data)} bytes)"


def sniff_mime(data: bytes) -> str | None:
    """JPEG or PNG from the file signature, otherwise None."""
    if data.startswith(b"\xff\xd8\xff"):
        return JPEG
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return PNG
    return None


def _as_cover(data: bytes) -> Cover | None:
    mime = sniff_mime(data)
    return Cover(bytes(data), mime) if mime else None


def load_image(path: Path) -> Cover:
    """Load an own cover image. Raises SettingsError if it is unusable."""
    try:
        size = path.stat().st_size
        if size > MAX_COVER_BYTES:
            raise SettingsError(
                Message(
                    "Das Coverbild {name} ist zu groß ({size} MB, höchstens {limit} MB).",
                    name=path.name,
                    size=Number(size / 1024 / 1024, 1),
                    limit=MAX_COVER_BYTES // 1024 // 1024,
                )
            )
        data = path.read_bytes()
    except OSError as exc:
        raise SettingsError(
            Message("Das Coverbild {name} ist nicht lesbar: {error}", name=path.name, error=exc)
        ) from exc
    cover = _as_cover(data)
    if cover is None:
        raise SettingsError(
            Message("Das Coverbild {name} ist kein JPEG- oder PNG-Bild.", name=path.name)
        )
    return cover


def wav_notice(name: str) -> Message:
    return Message("WAV kann kein Cover speichern, {name} wurde ohne Cover gespeichert.", name=name)


# --- Reading -----------------------------------------------------------------


def _front_first(pictures: list[Any]) -> list[Any]:
    """Front covers first, otherwise in file order."""
    return sorted(pictures, key=lambda picture: picture.type != PictureType.COVER_FRONT)


def _candidates(tagged: TaggedFile) -> list[bytes]:
    tags = tagged.existing_tags()
    if tagged.kind is TagKind.ID3:
        return [frame.data for frame in _front_first(tags.getall("APIC"))] if tags else []
    if tagged.kind is TagKind.MP4:
        return [bytes(item) for item in tags.get("covr", [])] if tags else []
    if tagged.is_flac:
        return [picture.data for picture in _front_first(tagged.file.pictures)]
    if tags is None:
        return []
    pictures = []
    for value in tags.get(_OGG_PICTURE_KEY, []):
        try:
            pictures.append(Picture(base64.b64decode(value)))
        except (binascii.Error, ValueError) as exc:
            logger.debug("Skipping broken Ogg picture in %s: %s", tagged.path, exc)
    found = [picture.data for picture in _front_first(pictures)]
    for value in tags.get("COVERART", []):
        try:
            found.append(base64.b64decode(value))
        except (binascii.Error, ValueError):
            continue
    return found


def _read_with_mutagen(path: Path) -> Cover | None:
    tagged = open_tagged(path)
    if tagged is None:
        return None
    for data in _candidates(tagged):
        cover = _as_cover(data)
        if cover is not None:
            return cover
    return None


def _extract_with_ffmpeg(
    source: Path, info: ProbeResult, cancel: threading.Event | None
) -> Cover | None:
    stream = info.cover
    if stream is None:
        return None
    # JPEG and PNG are copied unchanged, anything else (BMP, GIF, ...) becomes PNG.
    copy = stream.codec in ("mjpeg", "png")
    suffix = ".jpg" if stream.codec == "mjpeg" else ".png"
    with tempfile.TemporaryDirectory(prefix="tonspur-cover-") as folder:
        target = Path(folder) / f"cover{suffix}"
        args: list[str | Path] = [
            "-i",
            source,
            "-map",
            f"0:{stream.index}",
            "-frames:v",
            "1",
            "-c:v",
            "copy" if copy else "png",
            "-f",
            "image2",
            "-update",
            "1",
            target,
        ]
        run_ffmpeg(args, cancel=cancel, output=target)
        return _as_cover(target.read_bytes())


def read_cover(
    path: Path, info: ProbeResult | None = None, *, cancel: threading.Event | None = None
) -> Cover | None:
    """The cover of an audio or video file, or None.

    mutagen is tried first; if it finds nothing and ``info`` (the probe result of
    ``path``) shows an embedded picture, ffmpeg extracts it. An unreadable cover is
    logged and treated as missing. Raises CancelledError.
    """
    try:
        cover = _read_with_mutagen(path)
    except MetadataError as exc:
        logger.warning("Cover of %s not readable with mutagen: %s", path, exc)
        cover = None
    if cover is None and info is not None:
        try:
            cover = _extract_with_ffmpeg(path, info, cancel)
        except CancelledError:
            raise
        except (FfmpegError, OSError) as exc:
            logger.warning("Cover of %s not extractable: %s", path, exc)
    return cover


# --- Embedding ---------------------------------------------------------------


def _flac_picture(cover: Cover) -> Picture:
    picture = Picture()
    picture.type = PictureType.COVER_FRONT
    picture.mime = cover.mime
    picture.desc = ""
    picture.data = cover.data
    return picture


def embed_cover(path: Path, cover: Cover) -> Message | None:
    """Embed ``cover`` as the only picture of ``path``.

    Returns a user-facing notice instead for WAV, which cannot hold a cover.
    Raises MetadataError.
    """
    tagged = open_tagged(path)
    if tagged is None:
        raise MetadataError(
            Message("{name}: Cover werden in diesem Format nicht unterstützt.", name=path.name)
        )
    if tagged.is_wav:
        return wav_notice(path.name)

    if tagged.kind is TagKind.ID3:
        tags = tagged.tags()
        tags.delall("APIC")
        tags.add(
            APIC(
                encoding=3, mime=cover.mime, type=PictureType.COVER_FRONT, desc="", data=cover.data
            )
        )
    elif tagged.kind is TagKind.MP4:
        image_format = MP4Cover.FORMAT_JPEG if cover.mime == JPEG else MP4Cover.FORMAT_PNG
        tagged.tags()["covr"] = [MP4Cover(cover.data, imageformat=image_format)]
    elif tagged.is_flac:
        tagged.file.clear_pictures()
        tagged.file.add_picture(_flac_picture(cover))
    else:
        tags = tagged.tags()
        for key in (_OGG_PICTURE_KEY, *_OGG_LEGACY_KEYS):
            if key in tags:
                del tags[key]
        encoded = base64.b64encode(_flac_picture(cover).write()).decode("ascii")
        tags[_OGG_PICTURE_KEY] = [encoded]
    tagged.save()
    logger.debug("Embedded %r in %s", cover, path)
    return None
