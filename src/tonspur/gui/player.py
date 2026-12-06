"""Plays a rendered preview (tonspur.core.preview) through QtMultimedia.

The audio itself comes finished from core; here it is only handed to the sound card.
The one thing applied on the way is the gain of the loudness normalisation.
"""

import logging
from typing import BinaryIO

from PySide6.QtCore import QIODevice, QObject, QTimer, Signal
from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioSink, QMediaDevices

from tonspur.core.errors import TonspurError
from tonspur.core.i18n import _
from tonspur.core.preview import Preview, apply_gain

logger = logging.getLogger(__name__)

_POSITION_INTERVAL_MS = 30
_END_MARGIN = 0.05
"""Starting closer than this (seconds) to the end starts from the beginning."""


class PlaybackError(TonspurError):
    """The preview cannot be played, e.g. because there is no audio output."""


def create_sink(audio_format: QAudioFormat) -> QAudioSink:
    """A sink on the default audio output. Raises PlaybackError if there is none.

    The player creates its sinks only here; tests put a silent one in its place.
    """
    device = QMediaDevices.defaultAudioOutput()
    if device.isNull():
        raise PlaybackError(_("Kein Audiogerät für die Wiedergabe gefunden."))
    if not device.isFormatSupported(audio_format):
        raise PlaybackError(
            _("Das Audiogerät unterstützt {rate} Hz mit {channels} Kanälen nicht.").format(
                rate=audio_format.sampleRate(), channels=audio_format.channelCount()
            )
        )
    return QAudioSink(device, audio_format)


class PcmDevice(QIODevice):
    """Feeds the PCM file of a preview to the audio sink, from a given frame on."""

    def __init__(self, preview: Preview, first_frame: int = 0) -> None:
        super().__init__()
        self._preview = preview
        self._gain_db = preview.gain_db
        self._file: BinaryIO | None = None
        self._offset = min(max(first_frame, 0), preview.frames) * preview.bytes_per_frame
        self._size = preview.frames * preview.bytes_per_frame

    def open(self, mode: QIODevice.OpenModeFlag) -> bool:
        try:
            self._file = self._preview.path.open("rb")
        except OSError:
            logger.exception("Preview %s cannot be opened", self._preview.path)
            return False
        return super().open(mode)

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None
        super().close()

    def isSequential(self) -> bool:  # noqa: N802
        return True

    def remaining(self) -> int:
        return self._size - self._offset

    def bytesAvailable(self) -> int:  # noqa: N802
        return self.remaining() + super().bytesAvailable()

    def readData(self, maxlen: int) -> bytes:  # noqa: N802
        if self._file is None:
            return b""
        # Whole frames only, so the channels never swap places.
        frame = self._preview.bytes_per_frame
        wanted = min(maxlen, self.remaining())
        wanted -= wanted % frame
        if wanted <= 0:
            return b""
        self._file.seek(self._offset)
        data = self._file.read(wanted)
        data = data[: len(data) - len(data) % frame]
        if not data:
            self._size = self._offset  # the file is shorter than announced
            return b""
        self._offset += len(data)
        return apply_gain(data, self._gain_db)

    def writeData(  # noqa: N802
        self, data: bytes | bytearray | memoryview, length: int, /
    ) -> int:
        return -1


class Player(QObject):
    """Plays one preview at a time and reports where it is, in seconds of the source."""

    playingChanged = Signal(bool)  # noqa: N815
    positionChanged = Signal(float)  # noqa: N815
    finished = Signal()
    """The preview was played to its end (not sent when it is stopped)."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._preview: Preview | None = None
        self._sink: QAudioSink | None = None
        self._device: PcmDevice | None = None
        self._base = 0.0  # preview seconds at which the current sink started
        self._timer = QTimer(self)
        self._timer.setInterval(_POSITION_INTERVAL_MS)
        self._timer.timeout.connect(self._report_position)

    def is_playing(self) -> bool:
        return self._sink is not None

    def preview(self) -> Preview | None:
        """The preview being played, None while nothing plays."""
        return self._preview if self._sink is not None else None

    def position(self) -> float | None:
        """Current position in seconds of the source; None while nothing plays."""
        if self._sink is None or self._preview is None:
            return None
        played = self._base + self._sink.processedUSecs() / 1_000_000
        return self._preview.source_time(min(played, self._preview.duration))

    def play(self, preview: Preview, position: float | None = None) -> None:
        """Play ``preview`` from ``position`` (seconds of the source; None = from its
        beginning). Whatever played before is stopped. Raises PlaybackError."""
        self.stop()
        offset = preview.preview_time(position) if position is not None else 0.0
        if offset >= preview.duration - _END_MARGIN:
            offset = 0.0
        audio_format = QAudioFormat()
        audio_format.setSampleRate(preview.sample_rate)
        audio_format.setChannelCount(preview.channels)
        audio_format.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        sink = create_sink(audio_format)
        device = PcmDevice(preview, round(offset * preview.sample_rate))
        if not device.open(QIODevice.OpenModeFlag.ReadOnly):
            raise PlaybackError(_("Die Vorschau konnte nicht geöffnet werden."))

        self._preview, self._sink, self._device, self._base = preview, sink, device, offset
        sink.stateChanged.connect(lambda state, sink=sink: self._on_state(sink, state))
        sink.start(device)
        self._timer.start()
        self.playingChanged.emit(True)
        self._report_position()

    def seek(self, position: float) -> None:
        """Continue at ``position`` (seconds of the source); only while playing."""
        if self._sink is not None and self._preview is not None:
            self.play(self._preview, position)

    def stop(self) -> None:
        if self._sink is None:
            return
        sink, device = self._sink, self._device
        self._sink = self._device = None
        self._timer.stop()
        sink.stop()
        if device is not None:
            device.close()
        self.playingChanged.emit(False)

    def _report_position(self) -> None:
        position = self.position()
        if position is None or self._sink is None or self._preview is None:
            return
        self.positionChanged.emit(position)
        # The sink reports the end only once its buffer ran dry, noticeably late.
        played = self._base + self._sink.processedUSecs() / 1_000_000
        if played >= self._preview.duration:
            self._finish(self._sink)

    def _on_state(self, sink: QAudioSink, state: QAudio.State) -> None:
        if sink is not self._sink or self._device is None:
            return  # a sink that was stopped already
        # Idle with data left is only a gap in the delivery; at the end it is the end.
        if state == QAudio.State.IdleState and self._device.remaining() <= 0:
            # Not from inside the sink's own signal: it is stopped in a moment.
            QTimer.singleShot(0, lambda: self._finish(sink))
        elif state == QAudio.State.StoppedState:
            logger.warning("Audio output stopped by itself")
            QTimer.singleShot(0, lambda: self._finish(sink))

    def _finish(self, sink: QAudioSink) -> None:
        if sink is self._sink:
            self.stop()
            self.finished.emit()
