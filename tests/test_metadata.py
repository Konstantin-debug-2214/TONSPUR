"""Reading and writing tags and covers directly (metadata.py, cover.py)."""

from collections.abc import Callable
from pathlib import Path

import mutagen
import pytest
from mutagen.flac import FLAC
from mutagen.id3 import ID3
from mutagen.mp4 import MP4
from mutagen.oggvorbis import OggVorbis
from mutagen.wave import WAVE

from tonspur.core.cover import (
    JPEG,
    MAX_COVER_BYTES,
    PNG,
    Cover,
    embed_cover,
    load_image,
    read_cover,
    sniff_mime,
)
from tonspur.core.errors import MetadataError, SettingsError
from tonspur.core.metadata import (
    Tags,
    check_tags,
    ffmpeg_args,
    read_tags,
    tags_from_probe,
    write_tags,
)
from tonspur.core.probe import probe

# Umlauts, typographic quotes, CJK, emoji and characters that are special elsewhere.
SPECIAL = Tags(
    artist="Die Ärzte & Björk",
    title='„Schrei nach Liebe“ – Live in 東京 🎵 <1/2> "laut"',
    album="Ärztivität: Teil 2 (Ü-Edition)",
    year="1993",
)

TARGETS = ["mp3", "m4a", "ogg", "flac", "wav"]
COVER_TARGETS = ["mp3", "m4a", "ogg", "flac"]


# --- Tags without files ------------------------------------------------------


def test_merged_replaces_only_given_fields() -> None:
    source = Tags(artist="Alt", title="Titel", album="Album", year="2001")

    result = source.merged(Tags(title="Neu", album=""))

    assert result == Tags(artist="Alt", title="Neu", album="", year="2001")
    assert dict(result.items()) == {"artist": "Alt", "title": "Neu", "year": "2001"}


def test_items_strip_whitespace_and_skip_empty_values() -> None:
    assert Tags(artist="  Band ", title="   ", album=None).items() == [("artist", "Band")]


@pytest.mark.parametrize("year", [None, "", "1987", " 2024 "])
def test_check_tags_accepts_four_digit_years(year: str | None) -> None:
    check_tags(Tags(year=year))


@pytest.mark.parametrize("year", ["87", "19870", "1987-05-01", "neunzehn"])
def test_check_tags_rejects_other_years(year: str) -> None:
    with pytest.raises(SettingsError, match="vierstellig"):
        check_tags(Tags(year=year))


def test_tags_from_probe_uses_date_or_year() -> None:
    assert tags_from_probe({"artist": "A", "date": "1999", "genre": "Rock"}) == Tags(
        artist="A", year="1999"
    )
    assert tags_from_probe({"title": " ", "year": "2003"}) == Tags(year="2003")


def test_ffmpeg_args_drop_source_metadata_and_keep_selected_tags() -> None:
    probe_tags = {"major_brand": "isom", "genre": "Punk", "track": "3/12", "artist": "Alt"}

    args = ffmpeg_args(Tags(artist="Neu", year="1993"), probe_tags)

    assert args[:2] == ["-map_metadata", "-1"]
    values = [args[i + 1] for i, arg in enumerate(args) if arg == "-metadata"]
    assert values == ["artist=Neu", "date=1993", "genre=Punk", "track=3/12"]


# --- Cover images without files ----------------------------------------------


def test_sniff_mime() -> None:
    assert sniff_mime(b"\xff\xd8\xff\xe0rest") == JPEG
    assert sniff_mime(b"\x89PNG\r\n\x1a\nrest") == PNG
    assert sniff_mime(b"GIF89a") is None


def test_load_image_rejects_other_files(tmp_path: Path) -> None:
    text = tmp_path / "Notiz Ü.txt"
    text.write_text("kein Bild", encoding="utf-8")
    with pytest.raises(SettingsError, match="kein JPEG- oder PNG-Bild"):
        load_image(text)
    with pytest.raises(SettingsError, match="nicht lesbar"):
        load_image(tmp_path / "fehlt.png")


def test_load_image_rejects_huge_files(tmp_path: Path) -> None:
    huge = tmp_path / "Riesig.png"
    with huge.open("wb") as file:
        file.write(b"\x89PNG\r\n\x1a\n")
        file.truncate(MAX_COVER_BYTES + 1)
    with pytest.raises(SettingsError, match="zu groß"):
        load_image(huge)


# --- Tags in files -----------------------------------------------------------


@pytest.mark.ffmpeg
@pytest.mark.parametrize("ext", TARGETS)
def test_tags_round_trip_with_special_characters(make_audio: Callable[..., Path], ext: str) -> None:
    path = make_audio(f"Lied Ü.{ext}", duration=0.5)
    assert read_tags(path) == Tags()

    write_tags(path, SPECIAL)

    assert read_tags(path) == SPECIAL


@pytest.mark.ffmpeg
@pytest.mark.parametrize("ext", ["mp3", "m4a", "ogg", "flac"])
def test_written_tags_are_readable_by_ffprobe(make_audio: Callable[..., Path], ext: str) -> None:
    # A second, independent reader: catches encodings only mutagen understands.
    path = make_audio(f"Lied.{ext}", duration=0.5)
    write_tags(path, SPECIAL)

    tags = probe(path).tags

    assert (tags["artist"], tags["title"], tags["album"]) == (
        SPECIAL.artist,
        SPECIAL.title,
        SPECIAL.album,
    )
    assert tags["date"] == "1993"


@pytest.mark.ffmpeg
@pytest.mark.parametrize("ext", ["mp3", "wav"])
def test_id3_is_saved_as_v23_without_utf8(make_audio: Callable[..., Path], ext: str) -> None:
    path = make_audio(f"Lied.{ext}", duration=0.5)
    write_tags(path, SPECIAL)

    tags = ID3(path) if ext == "mp3" else WAVE(path).tags

    assert tags.version[:2] == (2, 3)
    assert "TYER" in tags or "TDRC" in tags
    # ID3v2.3 knows no UTF-8 (encoding 3); mutagen must have switched to UTF-16.
    assert all(frame.encoding in (0, 1) for frame in tags.values() if hasattr(frame, "encoding"))


@pytest.mark.ffmpeg
@pytest.mark.parametrize("ext", TARGETS)
def test_write_tags_clears_empty_fields_and_keeps_other_tags(
    make_audio: Callable[..., Path], ext: str
) -> None:
    path = make_audio(f"Lied.{ext}", duration=0.5, tags={"genre": "Punk"})
    write_tags(path, SPECIAL)

    write_tags(path, Tags(artist="", title="Nur Titel"))

    assert read_tags(path) == Tags(title="Nur Titel")
    assert probe(path).tags.get("genre") == "Punk"


@pytest.mark.ffmpeg
def test_read_tags_falls_back_to_ffprobe(make_audio: Callable[..., Path]) -> None:
    # ffmpeg writes WAV tags to the INFO chunk, which mutagen does not read.
    path = make_audio("Info.wav", duration=0.5, tags={"artist": "Ärztin", "date": "2001"})
    info = probe(path)

    assert read_tags(path) == Tags()
    assert read_tags(path, info.tags) == Tags(artist="Ärztin", year="2001")


@pytest.mark.ffmpeg
def test_mutagen_values_win_over_ffprobe(make_audio: Callable[..., Path]) -> None:
    path = make_audio("Lied.mp3", duration=0.5)
    write_tags(path, Tags(title="Aus mutagen"))

    tags = read_tags(path, {"title": "Aus ffprobe", "album": "Nur ffprobe"})

    assert tags == Tags(title="Aus mutagen", album="Nur ffprobe")


def test_unreadable_and_unsupported_files(tmp_path: Path) -> None:
    text = tmp_path / "Text.txt"
    text.write_text("kein Audio", encoding="utf-8")
    assert read_tags(text) == Tags()
    with pytest.raises(MetadataError, match="nicht unterstützt"):
        write_tags(text, SPECIAL)
    with pytest.raises(MetadataError, match="nicht lesbar"):
        read_tags(tmp_path / "fehlt.mp3")


# --- Covers in files ---------------------------------------------------------


@pytest.mark.ffmpeg
@pytest.mark.parametrize("ext", COVER_TARGETS)
@pytest.mark.parametrize("image", ["Bild.png", "Bild.jpg"])
def test_cover_round_trip(
    make_audio: Callable[..., Path], make_image: Callable[..., Path], ext: str, image: str
) -> None:
    path = make_audio(f"Lied.{ext}", duration=0.5)
    cover = load_image(make_image(image))
    assert read_cover(path) is None

    assert embed_cover(path, cover) is None

    assert read_cover(path) == cover
    # ffprobe sees it too, so other players will.
    info = probe(path)
    assert info.cover is not None
    assert info.cover.codec == ("png" if cover.mime == PNG else "mjpeg")


@pytest.mark.ffmpeg
@pytest.mark.parametrize("ext", COVER_TARGETS)
def test_embed_replaces_existing_cover_and_keeps_tags(
    make_audio: Callable[..., Path], make_image: Callable[..., Path], ext: str
) -> None:
    path = make_audio(f"Lied.{ext}", duration=0.5)
    write_tags(path, SPECIAL)
    embed_cover(path, load_image(make_image("Rot.png", color="red")))
    blue = load_image(make_image("Blau.jpg", color="blue"))

    embed_cover(path, blue)

    assert read_cover(path) == blue
    assert read_tags(path) == SPECIAL
    assert _picture_count(path) == 1


def _picture_count(path: Path) -> int:
    file = mutagen.File(path)
    if isinstance(file, FLAC):
        return len(file.pictures)
    if isinstance(file, MP4):
        return len(file.tags.get("covr", []))
    if isinstance(file, OggVorbis):
        return len(file.tags.get("METADATA_BLOCK_PICTURE", []))
    return len(file.tags.getall("APIC"))


@pytest.mark.ffmpeg
def test_wav_gets_no_cover_but_a_notice(
    make_audio: Callable[..., Path], make_image: Callable[..., Path]
) -> None:
    path = make_audio("Lied Ä.wav", duration=0.5)
    before = path.read_bytes()

    notice = embed_cover(path, load_image(make_image()))

    assert notice == "WAV kann kein Cover speichern, Lied Ä.wav wurde ohne Cover gespeichert."
    assert path.read_bytes() == before


@pytest.mark.ffmpeg
def test_read_cover_extracts_video_attachments_with_ffmpeg(
    make_video: Callable[..., Path], make_image: Callable[..., Path]
) -> None:
    image = make_image("Plakat.png")
    video = make_video("Film.mkv", duration=1, cover=image)
    info = probe(video)

    assert read_cover(video) is None, "mutagen cannot read MKV"
    assert read_cover(video, info) == Cover(image.read_bytes(), PNG)
