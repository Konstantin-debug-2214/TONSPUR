"""Exceptions raised by tonspur.core.

Messages are user-facing and translated (tonspur.core.i18n), because GUI and CLI show
them directly. They are ``Message`` objects, translated whenever ``str(exc)`` shows
them, so a kept error follows a change of language in the GUI.
"""

from pathlib import Path

from tonspur.core.i18n import Message


class TonspurError(Exception):
    """Base class for all errors raised by tonspur.core."""

    def __init__(self, message: Message | str = "") -> None:
        super().__init__(message)


class FfmpegNotFoundError(TonspurError):
    """An external binary (ffmpeg, ffprobe, ...) could not be found."""

    def __init__(self, name: str) -> None:
        super().__init__(
            Message(
                "{name} wurde nicht gefunden. Lege {name} in den Ordner vendor/ "
                "oder installiere es so, dass es im PATH liegt.",
                name=name,
            )
        )
        self.name = name


class FfmpegError(TonspurError):
    """An ffmpeg or ffprobe process failed."""

    def __init__(
        self, message: Message | str, returncode: int | None = None, stderr: str = ""
    ) -> None:
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr


class ProbeError(TonspurError):
    """A file could not be analysed with ffprobe."""

    def __init__(self, message: Message | str, path: Path) -> None:
        super().__init__(message)
        self.path = path


class SettingsError(TonspurError):
    """Invalid export settings, e.g. a quality level for a lossless format."""


class ConversionError(TonspurError):
    """A file cannot be converted, e.g. because it has no audio stream."""


class MetadataError(TonspurError):
    """Tags or a cover could not be read or written."""


class LookupUnavailableError(TonspurError):
    """An online service (MusicBrainz, AcoustID, Cover Art Archive) cannot be reached
    or answered with something unusable."""

    def __init__(self, service: str) -> None:
        super().__init__(Message("{service} nicht erreichbar.", service=service))
        self.service = service


class CancelledError(TonspurError):
    """A job was cancelled by the user."""

    def __init__(self) -> None:
        super().__init__(Message("Abgebrochen."))
