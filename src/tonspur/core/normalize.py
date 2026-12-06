"""Loudness normalisation in two passes.

Pass 1 measures the already edited signal with ffmpeg's loudnorm (EBU R128).
Pass 2 applies one constant gain with the volume filter, so the dynamics are never
changed. loudnorm itself is not used for pass 2: even with linear=true it silently
switches to dynamic compression when the peaks would exceed the true-peak limit
or when the measured loudness range is 0 (any very steady signal).

If the target cannot be reached without the peaks exceeding TARGET_TRUE_PEAK, the
gain is limited so the peaks land exactly on it, and the caller gets a notice.
"""

import json
import logging
import math
import re
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from tonspur.core.errors import FfmpegError
from tonspur.core.ffmpeg import ProgressCallback, run_ffmpeg
from tonspur.core.i18n import Message, Number

logger = logging.getLogger(__name__)

TARGET_LUFS = -14.0
"""Integrated loudness target, usual for music streaming (decided 2026-11-11)."""

TARGET_TRUE_PEAK = -1.0
"""Maximum true peak in dBTP; the gain never pushes the peaks above it."""

SILENCE_LUFS = -70.0
"""Below this measured loudness the signal counts as silent (EBU R128 gate)."""

LIMIT_TOLERANCE = 0.1
"""Peak limits smaller than this (in dB) are not worth a notice."""


@dataclass(frozen=True)
class LoudnessMeasurement:
    integrated: float
    """Integrated loudness in LUFS (-inf for silence)."""
    true_peak: float
    """True peak in dBTP."""
    loudness_range: float
    """Loudness range in LU."""
    threshold: float
    offset: float

    @property
    def is_silent(self) -> bool:
        return not math.isfinite(self.integrated) or self.integrated < SILENCE_LUFS


@dataclass(frozen=True)
class GainPlan:
    """The constant gain for pass 2."""

    gain_db: float
    resulting_lufs: float
    """Integrated loudness after the gain."""
    resulting_true_peak: float
    limited_by_peak: bool
    """True if TARGET_LUFS was not reachable without exceeding TARGET_TRUE_PEAK."""

    @property
    def filter(self) -> str:
        return f"volume={self.gain_db:.2f}dB"


def measure_filter() -> str:
    """loudnorm in measuring mode (pass 1)."""
    return f"loudnorm=I={TARGET_LUFS}:TP={TARGET_TRUE_PEAK}:print_format=json"


def parse_measurement(stderr: str) -> LoudnessMeasurement:
    """Read loudnorm's JSON block from ffmpeg's stderr."""
    blocks = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", stderr)
    if not blocks:
        raise FfmpegError(Message("Lautheitsmessung lieferte kein Ergebnis."), stderr=stderr)
    try:
        values = json.loads(blocks[-1])
        return LoudnessMeasurement(
            integrated=float(values["input_i"]),
            true_peak=float(values["input_tp"]),
            loudness_range=float(values["input_lra"]),
            threshold=float(values["input_thresh"]),
            offset=float(values["target_offset"]),
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise FfmpegError(Message("Lautheitsmessung ist unlesbar."), stderr=stderr) from exc


def plan_gain(measurement: LoudnessMeasurement) -> GainPlan:
    """Gain that reaches TARGET_LUFS, limited so the true peak stays at or below
    TARGET_TRUE_PEAK. Requires a non-silent measurement."""
    if measurement.is_silent:
        raise ValueError("cannot plan a gain for silence")
    wanted = TARGET_LUFS - measurement.integrated
    gain = wanted
    if math.isfinite(measurement.true_peak):
        gain = min(wanted, TARGET_TRUE_PEAK - measurement.true_peak)
    return GainPlan(
        gain_db=gain,
        resulting_lufs=measurement.integrated + gain,
        resulting_true_peak=measurement.true_peak + gain,
        limited_by_peak=wanted - gain > LIMIT_TOLERANCE,
    )


def silence_notice(name: str) -> Message:
    """Hint for a signal that is too quiet to be normalised."""
    return Message(
        "{name} ist nach der Bearbeitung zu leise zum Normalisieren, "
        "die Lautstärke bleibt unverändert.",
        name=name,
    )


def limit_notice(name: str, plan: GainPlan) -> Message:
    """Hint for a peak-limited gain."""
    values = {
        "name": name,
        "lufs": Number(plan.resulting_lufs, 1),
        "target": Number(TARGET_LUFS, 1),
        "peak": Number(TARGET_TRUE_PEAK, 1),
    }
    if plan.gain_db > 0:
        return Message(
            "{name} wurde nur auf {lufs} LUFS angehoben statt {target} LUFS, sonst würde es "
            "übersteuern (Spitzen über {peak} dBTP).",
            **values,
        )
    return Message(
        "{name} wurde nur auf {lufs} LUFS eingestellt statt {target} LUFS, sonst würde es "
        "übersteuern (Spitzen über {peak} dBTP).",
        **values,
    )


def measure(
    source: Path,
    *,
    stream_index: int | None = None,
    filters: Sequence[str] = (),
    duration: float | None = None,
    on_progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
) -> LoudnessMeasurement:
    """Measure the loudness of ``source`` after ``filters`` (pass 1)."""
    stream = f"0:{stream_index}" if stream_index is not None else "0:a:0"
    args: list[str | Path] = [
        "-i",
        source,
        "-map",
        stream,
        "-af",
        ",".join([*filters, measure_filter()]),
        "-f",
        "null",
        "-",
    ]
    result = run_ffmpeg(
        args, duration=duration, on_progress=on_progress, cancel=cancel, loglevel="info"
    )
    measurement = parse_measurement(result.stderr)
    logger.debug("Loudness of %s: %s", source, measurement)
    return measurement
