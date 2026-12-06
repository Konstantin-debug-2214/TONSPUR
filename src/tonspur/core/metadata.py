"""Read and write the main tags (artist, title, album, year) with mutagen.

Supported: MP3 and WAV (ID3v2.3), FLAC and Ogg (Vorbis comments), M4A and MP4
(iTunes atoms). For files mutagen cannot read, e.g. MKV, WebM or the INFO chunk of a
WAV, read_tags falls back to the tags ffprobe found.

During conversion ffmpeg copies no metadata of its own (videos carry container
leftovers such as major_brand or handler_name). It only writes the values from
ffmpeg_args; mutagen then sets the main fields exactly, carries over the
unsynchronised lyrics and embeds the cover. Comments are not carried over.
"""

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass, fields
from enum import StrEnum
from pathlib import Path
from typing import Any

import mutagen
from mutagen.aiff import AIFF
from mutagen.flac import FLAC
from mutagen.id3 import USLT, ID3FileType
from mutagen.id3 import Frames as ID3_FRAMES
from mutagen.mp4 import MP4
from mutagen.ogg import OggFileType
from mutagen.wave import WAVE

from tonspur.core.errors import MetadataError, SettingsError
from tonspur.core.i18n import Message

logger = logging.getLogger(__name__)

YEAR_PATTERN = re.compile(r"\d{4}")

# Further tags that are carried over from the source as they are (ffprobe names).
PASSTHROUGH_TAGS = ("album_artist", "genre", "track", "disc", "composer")

# Multiple values of one field (e.g. two artists) are shown joined.
_VALUE_SEPARATOR = "; "


@dataclass(frozen=True)
class Tags:
    """The main tags. None means "not set"; as an override, "" clears a field."""

    artist: str | None = None
    title: str | None = None
    album: str | None = None
    year: str | None = None

    def merged(self, overrides: "Tags") -> "Tags":
        """These tags with every field that is not None in ``overrides`` replaced."""
        values = {
            item.name: getattr(overrides, item.name)
            if getattr(overrides, item.name) is not None
            else getattr(self, item.name)
            for item in fields(self)
        }
        return Tags(**values)

    def items(self) -> list[tuple[str, str]]:
        """(field, value) for every field with a non-empty value."""
        return [
            (item.name, value.strip())
            for item in fields(self)
            if (value := getattr(self, item.name)) is not None and value.strip()
        ]


def check_tags(tags: Tags) -> None:
    """Validate manually entered tags. Raises SettingsError."""
    if tags.year and not YEAR_PATTERN.fullmatch(tags.year.strip()):
        raise SettingsError(
            Message("Das Jahr muss vierstellig sein, z. B. 1987 (nicht „{year}“).", year=tags.year)
        )


# --- mutagen files -----------------------------------------------------------


class TagKind(StrEnum):
    ID3 = "id3"
    VORBIS = "vorbis"
    MP4 = "mp4"


@dataclass(frozen=True)
class TaggedFile:
    """A file opened with mutagen whose tag format is known."""

    path: Path
    file: Any
    """The mutagen FileType object."""
    kind: TagKind

    @property
    def is_wav(self) -> bool:
        return isinstance(self.file, WAVE)

    @property
    def is_flac(self) -> bool:
        return isinstance(self.file, FLAC)

    def existing_tags(self) -> Any:
        """The tags, or None if the file has none yet."""
        return self.file.tags

    def tags(self) -> Any:
        """The tags, created if the file has none yet."""
        if self.file.tags is None:
            self.file.add_tags()
        return self.file.tags

    def save(self) -> None:
        try:
            if self.kind is TagKind.ID3:
                # ID3v2.3 is what Windows Explorer and most players read reliably;
                # mutagen converts the dates and text encodings accordingly.
                self.file.save(v2_version=3)
            else:
                self.file.save()
        except (mutagen.MutagenError, OSError) as exc:
            raise MetadataError(
                Message(
                    "Tags konnten nicht in {name} geschrieben werden: {error}",
                    name=self.path.name,
                    error=exc,
                )
            ) from exc


def open_tagged(path: Path) -> TaggedFile | None:
    """Open ``path`` with mutagen. None if its tag format is not supported.

    Raises MetadataError if the file cannot be read.
    """
    try:
        file = mutagen.File(path)
    except (mutagen.MutagenError, OSError) as exc:
        raise MetadataError(
            Message("Tags von {name} sind nicht lesbar: {error}", name=path.name, error=exc)
        ) from exc
    if isinstance(file, ID3FileType | WAVE | AIFF):
        kind = TagKind.ID3
    elif isinstance(file, FLAC | OggFileType):
        kind = TagKind.VORBIS
    elif isinstance(file, MP4):
        kind = TagKind.MP4
    else:
        return None
    return TaggedFile(path=path, file=file, kind=kind)


# Tag names per format, by Tags field.
_ID3_NAMES = {"artist": "TPE1", "title": "TIT2", "album": "TALB", "year": "TDRC"}
_VORBIS_NAMES = {"artist": "ARTIST", "title": "TITLE", "album": "ALBUM", "year": "DATE"}
_MP4_NAMES = {"artist": "\xa9ART", "title": "\xa9nam", "album": "\xa9alb", "year": "\xa9day"}
_PROBE_NAMES = {
    "artist": ("artist",),
    "title": ("title",),
    "album": ("album",),
    "year": ("date", "year"),
}
# ffmpeg's generic metadata keys, by Tags field.
_FFMPEG_NAMES = {"artist": "artist", "title": "title", "album": "album", "year": "date"}

# Unsynchronised lyrics. They are carried over with mutagen rather than ffmpeg, which
# would write them to MP3 as a TXXX frame instead of USLT.
_ID3_LYRICS = "USLT"
_ID3_LYRICS_LANGUAGE = "und"  # ISO 639-2 "undetermined"
_VORBIS_LYRICS = ("LYRICS", "UNSYNCEDLYRICS")  # written as the first, read from both
_MP4_LYRICS = "\xa9lyr"


def _joined(values: Any) -> str | None:
    text = _VALUE_SEPARATOR.join(str(value).strip() for value in values if str(value).strip())
    return text or None


def _read_values(kind: TagKind, tags: Any) -> Tags:
    values: dict[str, str | None] = {}
    for name in _ID3_NAMES:
        match kind:
            case TagKind.ID3:
                frame = tags.get(_ID3_NAMES[name])
                values[name] = _joined(frame.text) if frame is not None else None
            case TagKind.VORBIS:
                values[name] = _joined(tags.get(_VORBIS_NAMES[name], []))
            case TagKind.MP4:
                values[name] = _joined(tags.get(_MP4_NAMES[name], []))
    return Tags(**values)


def tags_from_probe(probe_tags: Mapping[str, str]) -> Tags:
    """Main tags from ffprobe's tag dictionary (keys in lower case)."""
    values: dict[str, str | None] = {}
    for name, keys in _PROBE_NAMES.items():
        found = (probe_tags.get(key, "").strip() for key in keys)
        values[name] = next((value for value in found if value), None)
    return Tags(**values)


def read_tags(path: Path, probe_tags: Mapping[str, str] | None = None) -> Tags:
    """Main tags of an audio or video file.

    Fields mutagen does not provide are taken from ``probe_tags`` (ProbeResult.tags),
    if given. Raises MetadataError if the file cannot be read.
    """
    tags = Tags()
    tagged = open_tagged(path)
    if tagged is not None and tagged.existing_tags() is not None:
        tags = _read_values(tagged.kind, tagged.existing_tags())
    if probe_tags is not None:
        tags = tags_from_probe(probe_tags).merged(tags)
    return tags


def lyrics_from_probe(probe_tags: Mapping[str, str]) -> str | None:
    """Unsynchronised lyrics from ffprobe's tag dictionary (keys in lower case).

    ffmpeg reports them as ``lyrics`` or, for ID3, as ``lyrics-<language>``.
    """
    for key, value in probe_tags.items():
        if (key == "lyrics" or key.startswith("lyrics-")) and value.strip():
            return value
    return None


def _read_lyrics(kind: TagKind, tags: Any) -> str | None:
    match kind:
        case TagKind.ID3:
            texts = [str(frame.text) for frame in tags.getall(_ID3_LYRICS)]
        case TagKind.VORBIS:
            texts = [str(text) for key in _VORBIS_LYRICS for text in tags.get(key, [])]
        case TagKind.MP4:
            texts = [str(text) for text in tags.get(_MP4_LYRICS, [])]
    return next((text for text in texts if text.strip()), None)


def read_lyrics(path: Path, probe_tags: Mapping[str, str] | None = None) -> str | None:
    """Unsynchronised lyrics (ID3 USLT, Vorbis LYRICS, MP4 ©lyr) of a file, or None.

    If mutagen finds none, ``probe_tags`` (ProbeResult.tags) are used, if given.
    Raises MetadataError if the file cannot be read.
    """
    lyrics = None
    tagged = open_tagged(path)
    if tagged is not None and tagged.existing_tags() is not None:
        lyrics = _read_lyrics(tagged.kind, tagged.existing_tags())
    if lyrics is None and probe_tags is not None:
        lyrics = lyrics_from_probe(probe_tags)
    return lyrics


def _set_lyrics(kind: TagKind, target: Any, lyrics: str) -> None:
    match kind:
        case TagKind.ID3:
            target.delall(_ID3_LYRICS)
            if lyrics.strip():
                target.add(USLT(encoding=3, lang=_ID3_LYRICS_LANGUAGE, desc="", text=lyrics))
        case TagKind.VORBIS:
            for key in _VORBIS_LYRICS:
                if key in target:
                    del target[key]
            if lyrics.strip():
                target[_VORBIS_LYRICS[0]] = [lyrics]
        case TagKind.MP4:
            target.pop(_MP4_LYRICS, None)
            if lyrics.strip():
                target[_MP4_LYRICS] = [lyrics]


def write_tags(path: Path, tags: Tags, *, lyrics: str | None = None) -> None:
    """Set the main tags of ``path`` to exactly ``tags``: empty or None fields are
    removed, other tags in the file stay. ``lyrics``, if not None, replaces the
    unsynchronised lyrics ("" removes them). Raises MetadataError."""
    tagged = open_tagged(path)
    if tagged is None:
        raise MetadataError(
            Message("{name}: Tags werden in diesem Format nicht unterstützt.", name=path.name)
        )
    target = tagged.tags()
    if lyrics is not None:
        _set_lyrics(tagged.kind, target, lyrics)
    values = dict(tags.items())
    for name in _ID3_NAMES:
        value = values.get(name)
        match tagged.kind:
            case TagKind.ID3:
                frame_id = _ID3_NAMES[name]
                target.delall(frame_id)
                if value:
                    target.add(ID3_FRAMES[frame_id](encoding=3, text=[value]))
            case TagKind.VORBIS:
                key = _VORBIS_NAMES[name]
                if key in target:
                    del target[key]
                if value:
                    target[key] = [value]
            case TagKind.MP4:
                key = _MP4_NAMES[name]
                target.pop(key, None)
                if value:
                    target[key] = [value]
    tagged.save()
    logger.debug("Wrote tags to %s: %s", path, tags)


def ffmpeg_args(tags: Tags, probe_tags: Mapping[str, str]) -> list[str]:
    """ffmpeg options that drop the source's metadata and write ``tags`` plus the
    PASSTHROUGH_TAGS of the source instead."""
    args = ["-map_metadata", "-1"]
    for name, value in tags.items():
        args += ["-metadata", f"{_FFMPEG_NAMES[name]}={value}"]
    for key in PASSTHROUGH_TAGS:
        value = probe_tags.get(key, "").strip()
        if value:
            args += ["-metadata", f"{key}={value}"]
    return args
