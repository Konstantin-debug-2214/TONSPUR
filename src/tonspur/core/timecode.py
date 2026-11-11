"""Parse and format time positions such as ``41.5``, ``0:41`` or ``1:02:03.25``."""

import math


def parse_time(text: str) -> float:
    """Seconds from ``ss``, ``mm:ss`` or ``hh:mm:ss``, each with optional fraction.

    A decimal comma is accepted (``0:41,5``). Raises ValueError for anything else.
    """
    parts = text.strip().replace(",", ".").split(":")
    if not 1 <= len(parts) <= 3 or any(not part for part in parts):
        raise ValueError(f"ungültige Zeitangabe: {text!r}")
    try:
        seconds = float(parts[-1])
        whole = [int(part) for part in parts[:-1]]
    except ValueError:
        raise ValueError(f"ungültige Zeitangabe: {text!r}") from None
    if not math.isfinite(seconds) or seconds < 0 or any(value < 0 for value in whole):
        raise ValueError(f"ungültige Zeitangabe: {text!r}")
    if whole and seconds >= 60:
        raise ValueError(f"ungültige Zeitangabe: {text!r} (Sekunden über 59)")
    if len(whole) == 2 and whole[1] >= 60:
        raise ValueError(f"ungültige Zeitangabe: {text!r} (Minuten über 59)")
    total = seconds
    multiplier = 60
    for value in reversed(whole):
        total += value * multiplier
        multiplier *= 60
    return total


def format_time(seconds: float) -> str:
    """``mm:ss`` or ``h:mm:ss`` (rounded down to whole seconds), as in the timeline."""
    whole = max(int(seconds), 0)
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"
