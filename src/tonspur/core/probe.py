"""Analyse media files with ffprobe: streams, duration, tags, embedded cover."""

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tonspur.core.errors import FfmpegError, ProbeError
from tonspur.core.ffmpeg import run_ffprobe
from tonspur.core.i18n import Message

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AudioStream:
    index: int
    codec: str
    sample_rate: int | None
    channels: int | None
    channel_layout: str | None
    bit_rate: int | None
    duration: float | None
    bits_per_sample: int | None = None
    """Bit depth of PCM/lossless sources (16, 24, 32); None for lossy codecs."""


@dataclass(frozen=True)
class CoverInfo:
    """An embedded cover picture (a video stream marked as attached picture)."""

    index: int
    codec: str
    width: int | None
    height: int | None


@dataclass(frozen=True)
class ProbeResult:
    path: Path
    format_name: str
    duration: float | None
    """Length in seconds; falls back to the audio stream if the container has none."""
    bit_rate: int | None
    audio_streams: tuple[AudioStream, ...]
    has_video: bool
    """True if the file has a real video stream (an embedded cover does not count)."""
    cover: CoverInfo | None
    tags: dict[str, str] = field(default_factory=dict)
    """Tags with lowercase keys. Container tags win over tags of the first audio stream."""

    @property
    def audio(self) -> AudioStream | None:
        """The first audio stream, which Tonspur processes."""
        return self.audio_streams[0] if self.audio_streams else None


def _to_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _to_float(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result >= 0 else None


def _bit_depth(stream: dict[str, Any]) -> int | None:
    # PCM reports bits_per_sample, FLAC bits_per_raw_sample; lossy codecs report 0 or N/A.
    depths = [_to_int(stream.get(key)) for key in ("bits_per_raw_sample", "bits_per_sample")]
    known = [depth for depth in depths if depth]
    return max(known) if known else None


def _lower_keys(tags: Any) -> dict[str, str]:
    if not isinstance(tags, dict):
        return {}
    return {str(key).lower(): str(value) for key, value in tags.items()}


def parse_probe_output(path: Path, data: dict[str, Any]) -> ProbeResult:
    """Build a ProbeResult from ffprobe's JSON (``-show_format -show_streams``)."""
    fmt = data.get("format") or {}
    audio_streams: list[AudioStream] = []
    audio_tags: dict[str, str] = {}
    has_video = False
    cover: CoverInfo | None = None

    for stream in data.get("streams") or []:
        codec_type = stream.get("codec_type")
        index = _to_int(stream.get("index"))
        if index is None:
            continue
        if codec_type == "audio":
            if not audio_streams:
                audio_tags = _lower_keys(stream.get("tags"))
            audio_streams.append(
                AudioStream(
                    index=index,
                    codec=str(stream.get("codec_name", "")),
                    sample_rate=_to_int(stream.get("sample_rate")),
                    channels=_to_int(stream.get("channels")),
                    channel_layout=stream.get("channel_layout"),
                    bit_rate=_to_int(stream.get("bit_rate")),
                    duration=_to_float(stream.get("duration")),
                    bits_per_sample=_bit_depth(stream),
                )
            )
        elif codec_type == "video":
            disposition = stream.get("disposition") or {}
            if disposition.get("attached_pic") == 1:
                if cover is None:
                    cover = CoverInfo(
                        index=index,
                        codec=str(stream.get("codec_name", "")),
                        width=_to_int(stream.get("width")),
                        height=_to_int(stream.get("height")),
                    )
            else:
                has_video = True

    duration = _to_float(fmt.get("duration"))
    if duration is None and audio_streams:
        duration = audio_streams[0].duration

    tags = {**audio_tags, **_lower_keys(fmt.get("tags"))}

    return ProbeResult(
        path=path,
        format_name=str(fmt.get("format_name", "")),
        duration=duration,
        bit_rate=_to_int(fmt.get("bit_rate")),
        audio_streams=tuple(audio_streams),
        has_video=has_video,
        cover=cover,
        tags=tags,
    )


def probe(path: Path) -> ProbeResult:
    """Analyse ``path`` with ffprobe.

    Raises ProbeError if the file does not exist or is not a readable media file.
    """
    if not path.is_file():
        raise ProbeError(Message("Datei nicht gefunden: {path}", path=path), path)
    try:
        output = run_ffprobe(
            ["-v", "error", "-print_format", "json", "-show_format", "-show_streams", path]
        )
    except FfmpegError as exc:
        raise ProbeError(
            Message("{name} lässt sich nicht lesen: {error}", name=path.name, error=exc), path
        ) from exc

    unexpected = Message("Unerwartete Antwort von ffprobe für {name}.", name=path.name)
    try:
        data = json.loads(output)
    except json.JSONDecodeError as exc:
        raise ProbeError(unexpected, path) from exc
    if not isinstance(data, dict):
        raise ProbeError(unexpected, path)

    result = parse_probe_output(path, data)
    logger.debug("Probed %s: %s", path, result)
    return result
