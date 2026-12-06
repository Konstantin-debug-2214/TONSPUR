"""Extract audio from videos and convert between audio formats.

Edits run as one ffmpeg filter chain in this order:
trim -> tape effect -> vocal removal -> loudness normalisation.
Tags and cover of the source are carried over (metadata.py, cover.py).
"""

import contextlib
import itertools
import logging
import math
import threading
from dataclasses import dataclass
from pathlib import Path

from tonspur.core import lookup as online
from tonspur.core import metadata
from tonspur.core import normalize as loudness
from tonspur.core.cover import Cover, embed_cover, load_image, read_cover
from tonspur.core.errors import (
    ConversionError,
    LookupUnavailableError,
    MetadataError,
    SettingsError,
)
from tonspur.core.ffmpeg import Progress, ProgressCallback, run_ffmpeg
from tonspur.core.formats import FORMATS, AudioFormat
from tonspur.core.i18n import Message, Number, _
from tonspur.core.metadata import Tags
from tonspur.core.probe import ProbeResult, probe
from tonspur.core.timecode import format_time

logger = logging.getLogger(__name__)

TEMPO_MIN = 0.5
TEMPO_MAX = 2.0

# Used for the tape effect if ffprobe reports no sample rate.
FALLBACK_SAMPLE_RATE = 44100

# Centre cancellation: both channels get (L - R) / 2. Halving keeps L - R from clipping;
# both channels stay in phase, so the result does not vanish on mono playback.
VOCAL_REMOVAL_FILTER = "pan=stereo|c0=0.5*c0-0.5*c1|c1=0.5*c0-0.5*c1"


@dataclass(frozen=True)
class ConvertResult:
    output: Path
    """The new file."""
    notices: tuple[Message, ...] = ()
    """User-facing hints, e.g. that vocal removal was not possible."""


# --- Paths -------------------------------------------------------------------


def target_path(
    source: Path, fmt: AudioFormat, out_dir: Path | None = None, *, stem: str | None = None
) -> Path:
    """Desired output path: source name (or ``stem``) with the new extension, in
    ``out_dir`` or next to the source. Conflicts are resolved later by
    reserve_unique_path."""
    directory = out_dir if out_dir is not None else source.parent
    return directory / f"{stem if stem is not None else source.stem}{FORMATS[fmt].extension}"


def clip_stem(stem: str, start: float | None, end: float | None) -> str:
    """File name (without extension) of a clip: "Lied – Ausschnitt 00.10–00.31", in
    English "Lied – Clip 00.10–00.31".

    The times are those of the source, written with dots because a file name on
    Windows holds no colon. Without ``end`` (unknown length) only the start is named.
    """
    times = format_time(start or 0.0).replace(":", ".")
    if end is not None:
        times += "–" + format_time(end).replace(":", ".")
    return _("{stem} – Ausschnitt {times}").format(stem=stem, times=times)


def reserve_unique_path(path: Path) -> Path:
    """Create an empty placeholder at ``path`` or, if taken, at ``name (1).ext``,
    ``name (2).ext`` and so on, and return it.

    Creating the file atomically keeps parallel jobs from choosing the same name.
    Existing files are never touched.
    """
    for number in itertools.count():
        candidate = path if number == 0 else path.with_name(f"{path.stem} ({number}){path.suffix}")
        try:
            with candidate.open("xb"):
                pass
        except FileExistsError:
            continue
        return candidate
    raise AssertionError("unreachable")


# --- Edit settings and filter chain ------------------------------------------


def semitones(tempo: float) -> float:
    """Pitch change of the tape effect in semitones (2.0x = +12)."""
    return 12 * math.log2(tempo)


def check_edit(start: float | None, end: float | None, tempo: float) -> None:
    """Validate trim times and tempo without knowing the file. Raises SettingsError."""
    if not math.isfinite(tempo) or not TEMPO_MIN <= tempo <= TEMPO_MAX:
        raise SettingsError(
            Message(
                "Das Tempo muss zwischen {low}× und {high}× liegen.",
                low=Number(TEMPO_MIN, 2),
                high=Number(TEMPO_MAX, 2),
            )
        )
    if start is not None and (not math.isfinite(start) or start < 0):
        raise SettingsError(Message("Die Startzeit darf nicht negativ sein."))
    if end is not None and (not math.isfinite(end) or end <= (start or 0.0)):
        raise SettingsError(Message("Die Endzeit muss nach der Startzeit liegen."))


def resolve_trim(
    start: float | None, end: float | None, duration: float | None, name: str
) -> tuple[float | None, float | None]:
    """Normalise trim times for a file of ``duration`` seconds.

    A start of 0 and an end at or beyond the file end mean "no trim" on that side.
    Raises SettingsError if the start lies beyond the end of the file.
    """
    start = start or None
    if duration is not None:
        if start is not None and start >= duration:
            raise SettingsError(
                Message(
                    "Die Startzeit {start} liegt hinter dem Ende von {name} ({duration}).",
                    start=format_time(start),
                    name=name,
                    duration=format_time(duration),
                )
            )
        if end is not None and end >= duration:
            end = None
    return start, end


def expected_duration(
    duration: float | None, start: float | None, end: float | None, tempo: float
) -> float | None:
    """Length of the result in seconds after trimming and the tape effect."""
    if duration is None:
        return None
    length = (end if end is not None else duration) - (start or 0.0)
    return max(length, 0.0) / tempo


def build_filters(
    *,
    sample_rate: int,
    start: float | None = None,
    end: float | None = None,
    tempo: float = 1.0,
    remove_vocals: bool = False,
) -> list[str]:
    """Filter chain for trim, tape effect and vocal removal (normalisation is added
    by convert after measuring). Shared with preview.py."""
    filters: list[str] = []
    if start or end is not None:
        bounds = []
        if start:
            bounds.append(f"start={start:.6f}")
        if end is not None:
            bounds.append(f"end={end:.6f}")
        filters += [f"atrim={':'.join(bounds)}", "asetpts=PTS-STARTPTS"]
    if tempo != 1.0:
        # Tape effect: playing faster raises the pitch, as on a tape machine.
        # Deliberately not atempo, which keeps the pitch.
        filters += [f"asetrate={round(sample_rate * tempo)}", f"aresample={sample_rate}"]
    if remove_vocals:
        filters.append(VOCAL_REMOVAL_FILTER)
    return filters


def vocal_removal_notice(name: str, channels: int | None) -> Message:
    """Hint for a source that is not stereo: it is converted without vocal removal."""
    if channels == 1:
        what = Message("Mono")
    elif channels:
        what = Message("{channels} Kanäle", channels=channels)
    else:
        what = Message("Kein Stereo")
    return Message(
        "{what}: Gesang entfernen nicht möglich, {name} ohne Effekt konvertiert.",
        what=what,
        name=name,
    )


def _scaled(
    callback: ProgressCallback | None, offset: float, scale: float, *, final: bool
) -> ProgressCallback | None:
    """Map a pass's progress onto a part of the overall 0..1 range."""
    if callback is None:
        return None

    def report(progress: Progress) -> None:
        fraction = None if progress.fraction is None else offset + scale * progress.fraction
        callback(
            Progress(
                processed=progress.processed,
                fraction=fraction,
                speed=progress.speed,
                done=progress.done and final,
            )
        )

    return report


# --- Tags and cover ----------------------------------------------------------


def _source_tags(source: Path, info: ProbeResult) -> Tags:
    try:
        return metadata.read_tags(source, info.tags)
    except MetadataError as exc:
        logger.warning("Using ffprobe tags only for %s: %s", source, exc)
        return metadata.tags_from_probe(info.tags)


def _source_lyrics(source: Path, info: ProbeResult) -> str | None:
    try:
        return metadata.read_lyrics(source, info.tags)
    except MetadataError as exc:
        logger.warning("Using ffprobe lyrics only for %s: %s", source, exc)
        return metadata.lyrics_from_probe(info.tags)


def _choose_cover(
    source: Path,
    info: ProbeResult,
    cover_image: Path | None,
    source_cover: bool,
    cancel: threading.Event | None,
) -> Cover | None:
    if cover_image is not None:
        return load_image(cover_image)
    if source_cover:
        return read_cover(source, info, cancel=cancel)
    return None


@dataclass(frozen=True)
class _OnlineMetadata:
    tags: Tags = Tags()
    """Fields found online; None where the source's value stays."""
    cover: Cover | None = None
    notices: tuple[Message, ...] = ()


def _online_metadata(
    source: Path, source_tags: Tags, want_cover: bool, cancel: threading.Event | None
) -> _OnlineMetadata:
    """Tags and cover of the best online match, if it is good enough.

    Never fails because a service is unreachable: the source's metadata stays and a
    notice says so. Raises CancelledError.
    """
    service = online.default_service()
    try:
        matches = service.search(source, source_tags, cancel=cancel)
    except LookupUnavailableError as exc:
        logger.warning("Online lookup for %s failed: %s", source, exc)
        return _OnlineMetadata(notices=(Message(online.UNAVAILABLE_NOTICE),))
    if not matches or matches[0].score < online.AUTO_APPLY_SCORE:
        return _OnlineMetadata(notices=(online.unmatched_notice(source.name),))

    best = matches[0]
    logger.info("Online match for %s: %s", source, best)
    cover: Cover | None = None
    notices: tuple[Message, ...] = ()
    if want_cover:
        try:
            cover = service.fetch_cover(best, cancel=cancel)
        except LookupUnavailableError as exc:
            logger.warning("Online cover for %s failed: %s", source, exc)
            notices = (Message(online.COVER_UNAVAILABLE_NOTICE),)
    return _OnlineMetadata(tags=best.tags, cover=cover, notices=notices)


# --- Conversion --------------------------------------------------------------


def convert(
    source: Path,
    fmt: AudioFormat,
    *,
    quality: int | None = None,
    out_dir: Path | None = None,
    start: float | None = None,
    end: float | None = None,
    tempo: float = 1.0,
    remove_vocals: bool = False,
    normalize: bool = False,
    clip: bool = False,
    tags: Tags | None = None,
    cover_image: Path | None = None,
    source_cover: bool = True,
    lookup: bool = False,
    on_progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
    info: ProbeResult | None = None,
) -> ConvertResult:
    """Convert the first audio stream of ``source`` (audio or video) to ``fmt``.

    ``quality`` is in kbit/s for lossy formats (default DEFAULT_QUALITY) and must be
    None for WAV and FLAC. The result goes to ``out_dir`` (created if missing) or
    next to the source; an existing file is never overwritten, the name gets
    " (1)", " (2)", ... instead.

    Edits, applied in this order: ``start``/``end`` trim in seconds of the source,
    ``tempo`` 0.5-2.0 changes speed and pitch together, ``remove_vocals`` cancels
    the centre of stereo sources, ``normalize`` brings the edited signal to
    TARGET_LUFS in two passes with one constant gain; if the peaks would exceed
    TARGET_TRUE_PEAK, it stays quieter and a notice says so (normalize.py).
    A source that is not stereo is converted without vocal removal; a notice says so.

    ``clip`` names the result as a part of the source, with the trim times in the file
    name: "Lied – Ausschnitt 00.10–00.31.mp3" (clip_stem).

    Artist, title, album, year, unsynchronised lyrics and the cover of the source
    are carried over, also from videos. Fields of ``tags`` that are not None replace
    the source's values ("" clears a field). ``cover_image`` (JPEG or PNG) replaces
    the source's cover; ``source_cover=False`` writes none. WAV gets no cover, a
    notice naming the new file says so.

    ``lookup`` searches the recording online (lookup.py) and, if the best match
    reaches AUTO_APPLY_SCORE, uses its tags and cover in place of the source's;
    ``tags`` and ``cover_image`` still win. If the search finds nothing reliable or
    the service is unreachable, the source's metadata stays and a notice says so.

    ``info`` is an existing probe result of ``source``; without it the file is probed.

    Raises SettingsError, ProbeError, ConversionError, FfmpegError, MetadataError or
    CancelledError.
    """
    spec = FORMATS[fmt]
    spec.check_quality(quality)
    check_edit(start, end, tempo)

    if info is None:
        info = probe(source)
    stream = info.audio
    if stream is None:
        raise ConversionError(Message("{name} enthält keine Tonspur.", name=source.name))
    notices: list[Message] = []
    if remove_vocals and stream.channels != 2:
        # Centre cancellation needs two channels; the file is converted without it.
        notices.append(vocal_removal_notice(source.name, stream.channels))
        remove_vocals = False

    start, end = resolve_trim(start, end, info.duration, source.name)
    sample_rate = stream.sample_rate or FALLBACK_SAMPLE_RATE
    filters = build_filters(
        sample_rate=sample_rate, start=start, end=end, tempo=tempo, remove_vocals=remove_vocals
    )
    duration = expected_duration(info.duration, start, end, tempo)
    stem = (
        clip_stem(source.stem, start, end if end is not None else info.duration) if clip else None
    )

    source_tags = _source_tags(source, info)
    online_cover: Cover | None = None
    if lookup:
        want_cover = cover_image is None and source_cover
        found = _online_metadata(source, source_tags, want_cover, cancel)
        source_tags = source_tags.merged(found.tags)
        online_cover = found.cover
        notices += found.notices
    final_tags = source_tags.merged(tags or Tags())
    lyrics = _source_lyrics(source, info)
    picture = online_cover or _choose_cover(source, info, cover_image, source_cover, cancel)

    progress = on_progress
    if normalize:
        measurement = loudness.measure(
            source,
            stream_index=stream.index,
            filters=filters,
            duration=duration,
            on_progress=_scaled(on_progress, 0.0, 0.5, final=False),
            cancel=cancel,
        )
        if measurement.is_silent:
            notices.append(loudness.silence_notice(source.name))
        else:
            plan = loudness.plan_gain(measurement)
            filters.append(plan.filter)
            if plan.limited_by_peak:
                notices.append(loudness.limit_notice(source.name, plan))
        progress = _scaled(on_progress, 0.5, 0.5, final=True)

    directory = out_dir if out_dir is not None else source.parent
    try:
        directory.mkdir(parents=True, exist_ok=True)
        target = reserve_unique_path(target_path(source, fmt, out_dir, stem=stem))
    except OSError as exc:
        raise ConversionError(
            Message(
                "Zielordner {folder} ist nicht beschreibbar: {error}", folder=directory, error=exc
            )
        ) from exc

    args: list[str | Path] = ["-i", source, "-map", f"0:{stream.index}"]
    if filters:
        args += ["-af", ",".join(filters)]
    args += [
        *spec.encoder_args(quality, stream.bits_per_sample),
        *metadata.ffmpeg_args(final_tags, info.tags),
        *spec.muxer_args,
        "-f",
        spec.container,
        target,
    ]
    logger.info("Converting %s -> %s", source, target)
    try:
        run_ffmpeg(args, duration=duration, on_progress=progress, cancel=cancel, output=target)
        metadata.write_tags(target, final_tags, lyrics=lyrics)
        if picture is not None:
            notice = embed_cover(target, picture)
            if notice is not None:
                notices.append(notice)
    except BaseException:
        # run_ffmpeg removes the output itself, except when it never started.
        with contextlib.suppress(OSError):
            target.unlink(missing_ok=True)
        raise
    return ConvertResult(output=target, notices=tuple(notices))
