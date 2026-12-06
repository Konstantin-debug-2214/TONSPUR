"""Shared fixtures. Test media is generated with ffmpeg's lavfi sources."""

import os
import subprocess
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

import httpx
import pytest

from binaries import REQUIRE_BINARIES_ENV, binaries_required
from tonspur.core import i18n, lookup
from tonspur.core.errors import FfmpegNotFoundError
from tonspur.core.ffmpeg import find_binary

# Generated files go into a folder with umlauts and spaces, so every test
# exercises such paths.
MEDIA_DIR_NAME = "Testmedien mit Ümläuten"

# The tests expect the texts in German, the source language, whatever the language of
# the machine (GitHub's runners are English); subprocesses inherit it. Tests of other
# languages switch with i18n.set_language or TONSPUR_LANG.
os.environ[i18n.LANG_ENV] = i18n.SOURCE_LANGUAGE
i18n.set_language(i18n.SOURCE_LANGUAGE)


@pytest.fixture(autouse=True)
def _german() -> Iterator[None]:
    """Every test starts in German and leaves German behind."""
    i18n.set_language(i18n.SOURCE_LANGUAGE)
    yield
    i18n.set_language(i18n.SOURCE_LANGUAGE)


def _ffmpeg_available() -> bool:
    try:
        find_binary("ffmpeg")
        find_binary("ffprobe")
    except FfmpegNotFoundError:
        return False
    return True


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    # Online tests only run when the -m expression names them (uv run pytest -m online).
    if "online" not in (config.option.markexpr or ""):
        skip_online = pytest.mark.skip(reason="Online-Test, nur mit -m online")
        for item in items:
            if "online" in item.keywords:
                item.add_marker(skip_online)

    if not _ffmpeg_available():
        if binaries_required():
            raise pytest.UsageError(
                f"ffmpeg/ffprobe nicht gefunden, aber {REQUIRE_BINARIES_ENV}=1 verlangt sie"
            )
        skip_ffmpeg = pytest.mark.skip(reason="ffmpeg/ffprobe nicht gefunden (vendor/ oder PATH)")
        for item in items:
            if "ffmpeg" in item.keywords:
                item.add_marker(skip_ffmpeg)


@pytest.fixture(autouse=True)
def _no_real_network(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Outside online tests every request of the shared lookup service fails loudly,
    and a real AcoustID key in the environment is hidden."""
    if "online" in request.keywords:
        return

    def refuse(http_request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"unmocked network request to {http_request.url.host}")

    service = lookup.LookupService(transport=httpx.MockTransport(refuse), sleep=lambda _: None)
    monkeypatch.setattr(lookup, "_default_service", service)
    monkeypatch.delenv(lookup.ACOUSTID_KEY_ENV, raising=False)


def _run_ffmpeg(args: Sequence[str | Path]) -> None:
    command = [str(find_binary("ffmpeg")), "-hide_banner", "-loglevel", "error", "-y"]
    command += [str(arg) for arg in args]
    subprocess.run(command, check=True, stdin=subprocess.DEVNULL, capture_output=True)


def _make_image(target: Path, color: str, size: int = 64) -> None:
    """Single-colour picture; JPEG or PNG follows from the suffix."""
    _run_ffmpeg(
        ["-f", "lavfi", "-i", f"color=c={color}:size={size}x{size}", "-frames:v", "1", target]
    )


@pytest.fixture
def media_dir(tmp_path: Path) -> Path:
    directory = tmp_path / MEDIA_DIR_NAME
    directory.mkdir()
    return directory


@pytest.fixture
def make_image(media_dir: Path) -> Callable[..., Path]:
    """Factory for a small single-colour JPEG or PNG (by suffix)."""

    def make(name: str = "Bild.png", *, color: str = "blue", size: int = 64) -> Path:
        target = media_dir / name
        _make_image(target, color, size)
        return target

    return make


@pytest.fixture
def make_audio(media_dir: Path) -> Callable[..., Path]:
    """Factory for a sine tone file; the codec follows from the file suffix.

    With ``cover=True`` a small red PNG (``<stem> Cover.png``) is embedded unchanged
    as attached picture, ``cover=<path>`` embeds that image (works for MP3, FLAC and
    M4A; ffmpeg cannot write covers to Ogg or WAV). ``codec_args`` are passed to the encoder,
    e.g. ``["-c:a", "pcm_s24le"]`` for a 24-bit WAV. ``lavfi`` replaces the sine
    source with any lavfi filtergraph (its output label must be ``[out0]`` if the
    graph has labels).
    """

    def make(
        name: str = "Sinus 440.wav",
        *,
        duration: float = 2.0,
        frequency: int = 440,
        channels: int = 2,
        sample_rate: int = 44100,
        tags: dict[str, str] | None = None,
        cover: bool | Path = False,
        codec_args: Sequence[str] = (),
        lavfi: str | None = None,
    ) -> Path:
        target = media_dir / name
        graph = lavfi or f"sine=frequency={frequency}:duration={duration}:sample_rate={sample_rate}"
        args: list[str | Path] = ["-f", "lavfi", "-i", graph]
        if cover:
            if isinstance(cover, Path):
                picture = cover
            else:
                picture = media_dir / f"{target.stem} Cover.png"
                _make_image(picture, "red")
            args += ["-i", picture, "-map", "0:a", "-map", "1:v"]
            args += ["-c:v", "copy", "-disposition:v", "attached_pic"]
        args += ["-ac", str(channels)]
        for key, value in (tags or {}).items():
            args += ["-metadata", f"{key}={value}"]
        if target.suffix.lower() == ".mp3":
            args += ["-id3v2_version", "3"]
        args += [*codec_args, target]
        _run_ffmpeg(args)
        return target

    return make


@pytest.fixture
def make_video(media_dir: Path) -> Callable[..., Path]:
    """Factory for a small video (MP4 or MKV by suffix) with a test picture and,
    unless ``audio=False``, a stereo sine tone.

    ``cover`` embeds an image unchanged: as attached picture in MP4, as attachment
    in MKV (which ffmpeg also reports as attached picture).
    """

    def make(
        name: str = "Video Ü.mp4",
        *,
        duration: float = 2.0,
        audio: bool = True,
        tags: dict[str, str] | None = None,
        cover: Path | None = None,
    ) -> Path:
        target = media_dir / name
        mkv = target.suffix.lower() == ".mkv"
        args: list[str | Path] = [
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size=160x120:rate=10:duration={duration}",
        ]
        if audio:
            args += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}"]
        if cover is not None and not mkv:
            args += ["-i", cover, "-map", "0:v", *(["-map", "1:a"] if audio else [])]
            args += ["-map", f"{2 if audio else 1}:v", "-c:v:1", "copy"]
            args += ["-disposition:v:1", "attached_pic"]
        if audio:
            args += ["-c:a", "aac", "-ac", "2", "-shortest"]
        args += ["-c:v:0", "mpeg4"]
        if cover is not None and mkv:
            mime = "image/jpeg" if cover.suffix.lower() in (".jpg", ".jpeg") else "image/png"
            args += ["-attach", cover, "-metadata:s:t", f"mimetype={mime}"]
        for key, value in (tags or {}).items():
            args += ["-metadata", f"{key}={value}"]
        args.append(target)
        _run_ffmpeg(args)
        return target

    return make
