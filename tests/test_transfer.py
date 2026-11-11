"""Tags and cover are carried over on conversion (convert, ExportSettings, CLI)."""

import base64
from collections.abc import Callable
from pathlib import Path

import mutagen
import pytest
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, USLT, PictureType
from mutagen.mp4 import MP4
from mutagen.oggvorbis import OggVorbis
from mutagen.wave import WAVE

from tonspur import cli
from tonspur.core.convert import convert
from tonspur.core.cover import PNG, Cover, load_image, read_cover
from tonspur.core.errors import SettingsError
from tonspur.core.formats import AudioFormat
from tonspur.core.jobs import ExportSettings
from tonspur.core.metadata import Tags, read_lyrics, read_tags
from tonspur.core.probe import probe

pytestmark = pytest.mark.ffmpeg

SOURCE_TAGS = Tags(
    artist="Die Ärzte & Björk",
    title="„Schrei nach Liebe“ – Live in 東京 🎵",
    album="Ärztivität: Teil 2",
    year="1993",
)
FFMPEG_TAGS = {
    "artist": SOURCE_TAGS.artist or "",
    "title": SOURCE_TAGS.title or "",
    "album": SOURCE_TAGS.album or "",
    "date": SOURCE_TAGS.year or "",
    "genre": "Punk",
}

SOURCES = ["mp3", "m4a", "ogg", "flac", "wav", "mp4", "mkv"]
TARGETS = list(AudioFormat)

# One target per source and at least one source per target stay in the fast run;
# the remaining combinations are marked slow.
_FAST_PAIRS = {
    ("mp3", AudioFormat.FLAC),
    ("m4a", AudioFormat.OGG),
    ("ogg", AudioFormat.MP3),
    ("flac", AudioFormat.M4A),
    ("wav", AudioFormat.MP3),
    ("mp4", AudioFormat.WAV),
    ("mkv", AudioFormat.FLAC),
}
MATRIX = [
    pytest.param(source, target, marks=() if (source, target) in _FAST_PAIRS else pytest.mark.slow)
    for source in SOURCES
    for target in TARGETS
]


def _add_ogg_cover(path: Path, image: Path) -> None:
    picture = Picture()
    picture.type = PictureType.COVER_FRONT
    picture.mime = PNG
    picture.data = image.read_bytes()
    file = OggVorbis(path)
    file.tags["METADATA_BLOCK_PICTURE"] = [base64.b64encode(picture.write()).decode("ascii")]
    file.save()


def _add_wav_cover(path: Path, image: Path) -> None:
    file = WAVE(path)
    file.add_tags()
    file.tags.add(APIC(encoding=3, mime=PNG, type=3, desc="", data=image.read_bytes()))
    file.save()


@pytest.fixture
def make_source(
    make_audio: Callable[..., Path],
    make_video: Callable[..., Path],
    make_image: Callable[..., Path],
) -> Callable[[str], tuple[Path, Cover]]:
    """Source of the given type with SOURCE_TAGS, genre "Punk" and a PNG cover.

    Tags are written by ffmpeg (for WAV into the INFO chunk). ffmpeg cannot embed
    covers in Ogg and WAV, those are added with mutagen directly.
    """

    def make(kind: str) -> tuple[Path, Cover]:
        image = make_image(f"Cover {kind}.png", color="green")
        name = f"Quelle Ü {kind}.{kind}"
        if kind in ("mp4", "mkv"):
            path = make_video(name, duration=1, tags=FFMPEG_TAGS, cover=image)
        elif kind in ("ogg", "wav"):
            path = make_audio(name, duration=1, tags=FFMPEG_TAGS)
            (_add_ogg_cover if kind == "ogg" else _add_wav_cover)(path, image)
        else:
            path = make_audio(name, duration=1, tags=FFMPEG_TAGS, cover=image)
        return path, Cover(image.read_bytes(), PNG)

    return make


@pytest.mark.parametrize(("kind", "target"), MATRIX)
def test_tags_and_cover_are_carried_over(
    make_source: Callable[[str], tuple[Path, Cover]],
    tmp_path: Path,
    kind: str,
    target: AudioFormat,
) -> None:
    source, cover = make_source(kind)
    info = probe(source)
    assert info.cover is not None, "precondition: source has a cover"

    result = convert(source, target, out_dir=tmp_path / "Ziel")

    assert result.output is not None
    assert read_tags(result.output) == SOURCE_TAGS
    if target is AudioFormat.WAV:
        assert read_cover(result.output) is None
        assert len(result.notices) == 1
        assert "WAV kann kein Cover speichern" in result.notices[0]
    else:
        assert read_cover(result.output) == cover
        assert result.notices == ()


@pytest.mark.parametrize("target", [AudioFormat.FLAC, AudioFormat.OGG, AudioFormat.MP3])
def test_video_leftovers_are_dropped_and_other_tags_kept(
    make_source: Callable[[str], tuple[Path, Cover]], target: AudioFormat
) -> None:
    source, _ = make_source("mp4")

    output = convert(source, target).output
    assert output is not None

    tags = probe(output).tags
    assert tags.get("genre") == "Punk"
    for leftover in ("major_brand", "minor_version", "compatible_brands", "handler_name"):
        assert leftover not in tags


LYRICS = "Erste Zeile – „Ü“\nZweite Zeile 東京 🎵\n\nRefrain: ä ö ü ß"


def _add_lyrics(path: Path) -> None:
    """Write LYRICS in the native field of the format, without tonspur's own code."""
    file = mutagen.File(path)
    if isinstance(file, MP4):
        file.tags["\xa9lyr"] = [LYRICS]
    elif isinstance(file, FLAC | OggVorbis):
        file.tags["LYRICS"] = [LYRICS]
    else:
        if file.tags is None:
            file.add_tags()
        file.tags.add(USLT(encoding=3, lang="deu", desc="", text=LYRICS))
    file.save()


def _stored_lyrics(path: Path) -> list[str]:
    """The lyrics in the native field of the format, read with mutagen directly."""
    file = mutagen.File(path)
    if isinstance(file, MP4):
        return list(file.tags.get("\xa9lyr", []))
    if isinstance(file, FLAC | OggVorbis):
        return list(file.tags.get("LYRICS", []))
    return [frame.text for frame in file.tags.getall("USLT")] if file.tags else []


@pytest.mark.parametrize(
    ("kind", "target"),
    [
        ("mp3", AudioFormat.FLAC),
        ("flac", AudioFormat.M4A),
        ("m4a", AudioFormat.OGG),
        ("ogg", AudioFormat.MP3),
        ("mp3", AudioFormat.WAV),
        # Not readable with mutagen: the lyrics come from ffprobe.
        ("mkv", AudioFormat.MP3),
    ],
)
def test_lyrics_are_carried_over(
    make_audio: Callable[..., Path],
    make_video: Callable[..., Path],
    kind: str,
    target: AudioFormat,
) -> None:
    if kind == "mkv":
        source = make_video("Lied Ü.mkv", duration=1, tags={"lyrics": LYRICS})
    else:
        source = make_audio(f"Lied Ü.{kind}", duration=1, tags={"title": "Mit Text"})
        _add_lyrics(source)

    output = convert(source, target, out_dir=source.parent / "Ziel").output

    assert output is not None
    assert _stored_lyrics(output) == [LYRICS]
    assert read_lyrics(output) == LYRICS
    assert read_tags(output).title == (None if kind == "mkv" else "Mit Text")


def test_comment_is_not_carried_over_and_no_lyrics_are_invented(
    make_audio: Callable[..., Path],
) -> None:
    source = make_audio("Lied.flac", duration=1, tags={"comment": "Gerippt mit X", "genre": "Pop"})
    assert probe(source).tags.get("comment") == "Gerippt mit X", "precondition"

    for target in (AudioFormat.MP3, AudioFormat.OGG, AudioFormat.M4A):
        output = convert(source, target).output

        assert output is not None
        tags = probe(output).tags
        assert tags.get("genre") == "Pop"
        assert not any(key.startswith("comment") for key in tags)
        assert _stored_lyrics(output) == []


def test_manual_values_replace_single_fields(
    make_source: Callable[[str], tuple[Path, Cover]],
) -> None:
    source, _ = make_source("mp3")

    output = convert(
        source, AudioFormat.FLAC, tags=Tags(title="Neuer Titel – „Ü“", artist="", year="2024")
    ).output

    assert output is not None
    assert read_tags(output) == Tags(
        title="Neuer Titel – „Ü“", album=SOURCE_TAGS.album, year="2024"
    )


def test_manual_values_on_a_source_without_tags(make_audio: Callable[..., Path]) -> None:
    source = make_audio("Ohne Tags.wav", duration=1)

    plain = convert(source, AudioFormat.MP3)
    named = convert(source, AudioFormat.M4A, tags=Tags(artist="Ich"))

    assert plain.output is not None and named.output is not None
    assert read_tags(plain.output) == Tags()
    assert read_cover(plain.output) is None
    assert plain.notices == ()
    assert read_tags(named.output) == Tags(artist="Ich")


@pytest.mark.parametrize(
    "target", [AudioFormat.MP3, AudioFormat.M4A, AudioFormat.OGG, AudioFormat.FLAC]
)
def test_own_cover_replaces_the_source_cover(
    make_source: Callable[[str], tuple[Path, Cover]],
    make_image: Callable[..., Path],
    target: AudioFormat,
) -> None:
    source, original = make_source("mp3")
    image = make_image("Eigenes Bild Ä.jpg", color="yellow")

    output = convert(source, target, cover_image=image).output

    assert output is not None
    own = read_cover(output)
    assert own == load_image(image)
    assert own != original
    assert read_tags(output) == SOURCE_TAGS


def test_own_cover_on_wav_gives_a_notice(
    make_audio: Callable[..., Path], make_image: Callable[..., Path]
) -> None:
    source = make_audio("Lied.mp3", duration=1)

    result = convert(source, AudioFormat.WAV, cover_image=make_image())

    assert result.output is not None
    assert read_cover(result.output) is None
    # The notice names the new file, not the source.
    assert result.notices == (
        "WAV kann kein Cover speichern, Lied.wav wurde ohne Cover gespeichert.",
    )


def test_without_source_cover(make_source: Callable[[str], tuple[Path, Cover]]) -> None:
    source, _ = make_source("flac")

    to_mp3 = convert(source, AudioFormat.MP3, source_cover=False)
    to_wav = convert(source, AudioFormat.WAV, source_cover=False)

    assert to_mp3.output is not None and to_wav.output is not None
    assert read_cover(to_mp3.output) is None
    assert read_tags(to_mp3.output) == SOURCE_TAGS
    assert to_wav.notices == (), "no cover, so nothing to warn about"


def test_bad_own_cover_fails_before_writing(
    make_audio: Callable[..., Path], tmp_path: Path
) -> None:
    source = make_audio("Lied.wav", duration=1)
    text = tmp_path / "Kein Bild.png"
    text.write_text("kein Bild", encoding="utf-8")

    with pytest.raises(SettingsError, match="kein JPEG- oder PNG-Bild"):
        convert(source, AudioFormat.MP3, cover_image=text)

    assert not source.with_suffix(".mp3").exists()


# --- ExportSettings ----------------------------------------------------------


def test_export_settings_validate_tags_and_cover(tmp_path: Path) -> None:
    with pytest.raises(SettingsError, match="vierstellig"):
        ExportSettings(AudioFormat.MP3, tags=Tags(year="93")).validate()
    with pytest.raises(SettingsError, match="nicht lesbar"):
        ExportSettings(AudioFormat.MP3, cover_image=tmp_path / "fehlt.png").validate()
    ExportSettings(AudioFormat.MP3, tags=Tags(year="1993")).validate()


# --- CLI ---------------------------------------------------------------------


def test_cli_tag_and_cover_options(
    make_source: Callable[[str], tuple[Path, Cover]],
    make_image: Callable[..., Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    source, _ = make_source("m4a")
    image = make_image("CLI Cover.png", color="white")
    args = ["convert", str(source), "-f", "mp3", "--artist", "Ärztin", "--title", "Ü 東京"]
    args += ["--album", "", "--year", "2001", "--cover", str(image)]

    assert cli.main(args) == 0

    output = Path(capsys.readouterr().out.strip())
    assert read_tags(output) == Tags(artist="Ärztin", title="Ü 東京", year="2001")
    assert read_cover(output) == load_image(image)


def test_cli_no_cover(
    make_source: Callable[[str], tuple[Path, Cover]], capsys: pytest.CaptureFixture[str]
) -> None:
    source, _ = make_source("mp3")

    assert cli.main(["convert", str(source), "-f", "flac", "--no-cover"]) == 0

    output = Path(capsys.readouterr().out.strip())
    assert read_cover(output) is None
    assert read_tags(output) == SOURCE_TAGS


def test_cli_wav_cover_notice(
    make_source: Callable[[str], tuple[Path, Cover]], capsys: pytest.CaptureFixture[str]
) -> None:
    source, _ = make_source("mp3")

    assert cli.main(["convert", str(source), "-f", "wav"]) == 0

    assert "Hinweis: WAV kann kein Cover speichern" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--year", "93"], "vierstellig"),
        (["--cover", "Bild.png", "--no-cover"], "not allowed with"),
    ],
)
def test_cli_rejects_bad_tag_options(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], args: list[str], message: str
) -> None:
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["convert", str(tmp_path / "x.wav"), "-f", "mp3", *args])

    assert exc_info.value.code == 2
    assert message in capsys.readouterr().err


def test_cli_reports_unusable_cover(
    make_audio: Callable[..., Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = make_audio("Lied.wav", duration=1)

    assert cli.main(["convert", str(source), "-f", "mp3", "--cover", str(tmp_path / "x.png")]) == 1

    assert "Fehler: Das Coverbild x.png ist nicht lesbar" in capsys.readouterr().err
