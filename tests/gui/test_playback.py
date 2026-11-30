"""Waveform with trim markers, timeline and preview playback."""

import math
import struct
import threading
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtMultimedia import QAudioDevice, QAudioFormat
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from support import FakeSink, drag, layout_problems, wait_until

from tonspur.core.formats import AudioFormat
from tonspur.core.jobs import JobState
from tonspur.core.preview import Preview, apply_gain
from tonspur.core.probe import probe
from tonspur.core.waveform import Waveform
from tonspur.gui import player as player_module
from tonspur.gui import session as session_module
from tonspur.gui import theme
from tonspur.gui.player import PcmDevice, PlaybackError, Player
from tonspur.gui.theme import Text
from tonspur.gui.waveform_view import (
    CUT_END,
    CUT_END_LABEL,
    CUT_START,
    CUT_START_LABEL,
    END,
    LOADING,
    POSITION,
    START,
    UNAVAILABLE,
    Timeline,
    WaveformView,
    track_x,
)
from tonspur.gui.widgets import Icon, text_width
from tonspur.gui.window import MainWindow

REAL_CREATE_SINK = player_module.create_sink
"""Taken before the fixture `sinks` puts a silent one in its place."""

MIDDLE = 60  # a height at which the markers are grabbed and the bars are hit
WIDTH = 632  # track of 600 px: one second of a 100 s file is 6 px


def click(view: WaveformView, x: float) -> None:
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=QPoint(round(x), MIDDLE))
    QApplication.processEvents()


def make_view(duration: float | None = 100.0) -> WaveformView:
    view = WaveformView()
    view.resize(WIDTH, theme.WAVEFORM_HEIGHT)
    view.set_file(duration)
    view.set_waveform(Waveform(peaks=(0.2, 1.0, 0.6, 0.8) * 50, seconds_per_peak=0.5))
    return view


def colour_at(view: WaveformView, seconds: float) -> str:
    """Colour of the bar that covers ``seconds``, just above its foot."""
    index = int(seconds / 100.0 * view.bar_count())
    pitch = (view.width() - 2 * theme.WAVEFORM_INSET) / view.bar_count()
    x = round(theme.WAVEFORM_INSET + (index + 0.5) * pitch)
    y = view.height() - theme.BAR_BOTTOM - 1
    return view.grab().toImage().pixelColor(x, y).name().upper()


# --- Waveform ----------------------------------------------------------------


def test_bars_are_coloured_inside_the_trim_and_grey_outside(qapp: QApplication) -> None:
    view = make_view()
    assert view.trim() == (0.0, 100.0)
    assert {colour_at(view, seconds) for seconds in (5, 50, 95)} == {theme.BAR_ON}

    view.set_trim(30.0, 70.0)

    assert [colour_at(view, seconds) for seconds in (5, 20, 40, 50, 60, 80, 95)] == [
        theme.BAR_OFF, theme.BAR_OFF, theme.BAR_ON, theme.BAR_ON, theme.BAR_ON,
        theme.BAR_OFF, theme.BAR_OFF,
    ]  # fmt: skip
    assert view.bar_count() == (600 + theme.BAR_GAP) // (theme.BAR_WIDTH + theme.BAR_GAP)


def test_box_and_markers_are_drawn_in_the_design_colours(qapp: QApplication) -> None:
    view = make_view()
    view.set_trim(30.0, 70.0)
    view.set_position(50.0)
    image = view.grab().toImage()

    def colour(x: int, y: int) -> str:
        return image.pixelColor(x, y).name().upper()

    assert view.height() == 136
    assert colour(view.width() // 4, 3) == theme.RECESS
    for index in (0, 1):
        assert colour(view.marker_x(index), 5) == theme.INK, "marker line"
        assert colour(view.marker_x(index) + 3, theme.MARKER_HANDLE_TOP + 12) == theme.INK, "handle"
        assert colour(view.marker_x(index) + 3, theme.MARKER_HANDLE_TOP - 3) != theme.INK
    assert colour(round(view.x_at(50.0)), MIDDLE) == theme.ACCENT, "playback position"


def test_markers_are_dragged(qapp: QApplication) -> None:
    view = make_view()
    changes: list[tuple[float, float]] = []
    view.trimChanged.connect(lambda start, end: changes.append((start, end)))
    assert (view.marker_x(0), view.marker_x(1)) == (16, 616)

    drag(view, QPoint(view.marker_x(0), MIDDLE), QPoint(round(view.x_at(30.0)), MIDDLE))

    assert view.trim() == (pytest.approx(30.0, abs=0.2), 100.0)
    assert changes[-1] == view.trim()
    assert [start for start, _ in changes] == sorted(start for start, _ in changes)
    assert view.marker_x(0) == round(view.x_at(30.0))

    # Grabbed a few pixels beside the line: still the marker.
    drag(view, QPoint(view.marker_x(1) - 6, MIDDLE), QPoint(round(view.x_at(80.0)), MIDDLE))

    assert view.trim() == (pytest.approx(30.0, abs=0.2), pytest.approx(80.0, abs=0.2))


def test_markers_stop_at_the_edges_and_at_each_other(qapp: QApplication) -> None:
    view = make_view()
    view.set_trim(40.0, 60.0)

    drag(view, QPoint(view.marker_x(0), MIDDLE), QPoint(view.width() - 5, MIDDLE))
    assert view.trim() == (59.0, 60.0), "the start stays one per cent of the file before the end"

    drag(view, QPoint(view.marker_x(1), MIDDLE), QPoint(3, MIDDLE))
    assert view.trim() == (59.0, 60.0)

    drag(view, QPoint(view.marker_x(0), MIDDLE), QPoint(-40, MIDDLE))
    drag(view, QPoint(view.marker_x(1), MIDDLE), QPoint(view.width() + 40, MIDDLE))
    assert view.trim() == (0.0, 100.0)


def test_click_asks_for_the_position(qapp: QApplication) -> None:
    view = make_view()
    view.set_trim(30.0, 70.0)
    seeks: list[float] = []
    trims: list[tuple[float, float]] = []
    view.seekRequested.connect(seeks.append)
    view.trimChanged.connect(lambda start, end: trims.append((start, end)))

    click(view, view.x_at(50.0))
    click(view, view.x_at(10.0))  # outside the trim: its nearest edge
    click(view, view.x_at(95.0))

    assert seeks == [pytest.approx(50.0, abs=0.1), 30.0, 70.0]
    assert trims == [] and view.trim() == (30.0, 70.0)
    assert view.position() is None, "the view only asks; the window decides"


def test_view_without_a_duration_ignores_the_mouse(qapp: QApplication) -> None:
    view = make_view(duration=None)
    seeks: list[float] = []
    view.seekRequested.connect(seeks.append)

    click(view, 300)
    drag(view, QPoint(16, MIDDLE), QPoint(300, MIDDLE))

    assert seeks == [] and view.trim() == (0.0, 0.0)


def test_message_stands_in_for_missing_levels(qapp: QApplication) -> None:
    view = make_view()
    assert view.message() == ""

    view.set_waveform(None, LOADING)
    assert view.message() == LOADING == "WELLENFORM WIRD BERECHNET …"
    assert view.waveform() is None

    view.set_file(50.0)
    assert (view.message(), view.trim(), view.position()) == ("", (0.0, 50.0), None)


# --- Time at the playback line -----------------------------------------------


def test_time_stands_at_the_top_of_the_playback_line(qapp: QApplication) -> None:
    view = make_view()
    assert view.position_text() is None and view.position_label_rect() is None

    view.set_position(83.4)

    label = view.position_label_rect()
    assert view.position_text() == "01:23" and label is not None
    assert label.center().x() == pytest.approx(view.x_at(83.4)), "centred on the line"
    assert label.top() >= 0 and label.bottom() < theme.MARKER_HANDLE_TOP, "above the handles"
    image = view.grab().toImage()
    colours = {
        image.pixelColor(x, y).name().upper()
        for x in range(round(label.left()), round(label.right()))
        for y in range(round(label.top()), round(label.bottom()))
    }
    assert theme.ACCENT in colours and theme.RECESS in colours
    assert theme.INK not in colours

    view.set_position(None)
    assert view.position_text() is None


@pytest.mark.parametrize("seconds", [0.0, 0.4, 2.0, 50.0, 98.0, 99.7, 100.0])
def test_time_at_the_line_never_leaves_the_box(qapp: QApplication, seconds: float) -> None:
    view = make_view()
    view.set_position(seconds)

    label = view.position_label_rect()

    assert label is not None
    assert label.left() >= theme.POSITION_LABEL_INSET
    assert label.right() <= view.width() - theme.POSITION_LABEL_INSET
    assert label.width() >= text_width(Text.TIME_ACTIVE, "00:00"), "never squeezed"
    # Clear of the rounded corners: the box colour on every side of the text.
    image = view.grab().toImage()
    for x in (round(label.left()) - 2, round(label.right()) + 1):
        assert image.pixelColor(x, round(label.center().y())).name().upper() in (
            theme.RECESS,
            theme.INK,  # a marker standing right next to it
        )


def handle_distance(view: WaveformView) -> float:
    """Shortest distance of the time at the line from the two marker handles."""
    label = view.position_label_rect()
    assert label is not None
    distances = []
    for index in (0, 1):
        handle = view.marker_handle_rect(index)
        across = max(label.left() - handle.right(), handle.left() - label.right(), 0.0)
        down = max(label.top() - handle.bottom(), handle.top() - label.bottom(), 0.0)
        distances.append(math.hypot(across, down))
    return min(distances)


def test_time_at_the_line_steps_aside_next_to_a_marker_handle(qapp: QApplication) -> None:
    view = make_view()
    view.set_trim(30.0, 70.0)
    assert theme.POSITION_LABEL_CLEARANCE == 6

    # Far from the handles: centred on the line.
    view.set_position(50.0)
    label = view.position_label_rect()
    assert label is not None and label.center().x() == pytest.approx(view.x_at(50.0))

    # Right on the start marker: beside it, on the side that keeps it nearest.
    view.set_position(30.0)
    label = view.position_label_rect()
    handle = view.marker_handle_rect(0)
    assert label is not None
    assert label.left() >= handle.right() + 6 or label.right() <= handle.left() - 6
    assert abs(label.center().x() - view.x_at(30.0)) < label.width(), "still at the line"
    assert handle_distance(view) >= 6

    # A little to the right of the marker the time stands right of the line, a little
    # to the left of the end marker left of it: the other side each time.
    view.set_position(31.0)
    label = view.position_label_rect()
    assert label is not None and label.left() >= view.marker_handle_rect(0).right() + 6
    view.set_position(69.0)
    label = view.position_label_rect()
    assert label is not None and label.right() <= view.marker_handle_rect(1).left() - 6

    # The marker line stays whole: the patch behind the time no longer covers it.
    view.set_position(30.0)
    image = view.grab().toImage()
    assert image.pixelColor(view.marker_x(0), 12).name().upper() in (theme.INK, theme.ACCENT)


@pytest.mark.parametrize(
    ("start", "end"),
    [(0.0, 100.0), (30.0, 70.0), (0.0, 3.0), (97.0, 100.0), (49.0, 50.0), (1.0, 99.0), (5.0, 12.0)],
)
def test_time_at_the_line_always_keeps_its_distance_from_the_handles(
    qapp: QApplication, start: float, end: float
) -> None:
    view = make_view()
    view.set_trim(start, end)

    for step in range(0, 1001, 4):
        view.set_position(step / 10)
        label = view.position_label_rect()
        assert label is not None
        assert handle_distance(view) >= 6, f"position {step / 10}"
        assert label.left() >= theme.POSITION_LABEL_INSET
        assert label.right() <= view.width() - theme.POSITION_LABEL_INSET


def test_time_of_a_long_file_shows_hours(qapp: QApplication) -> None:
    view = make_view(duration=7200.0)
    view.set_position(7199.0)

    label = view.position_label_rect()

    assert view.position_text() == "1:59:59" and label is not None
    assert label.right() <= view.width() - theme.POSITION_LABEL_INSET


# --- Timeline ----------------------------------------------------------------


def make_timeline(duration: float | None = 232.0, width: int = 868) -> Timeline:
    timeline = Timeline()
    timeline.resize(width, timeline.sizeHint().height())
    timeline.set_duration(duration)
    return timeline


def assert_tidy(timeline: Timeline) -> None:
    """Every text is inside the timeline and none touches another."""
    spans = sorted((shown.rect.left(), shown.rect.right()) for shown in timeline.texts().values())
    assert spans, "at least one text is always there"
    assert spans[0][0] >= 0 and spans[-1][1] <= timeline.width()
    for (_, right), (left, _) in zip(spans, spans[1:], strict=False):
        assert left - right >= 10, f"{timeline.texts()}"


def marker(timeline: Timeline, seconds: float) -> float:
    return track_x(timeline.width(), 232.0, seconds)


def test_timeline_shows_start_trim_points_and_end(qapp: QApplication) -> None:
    timeline = make_timeline()
    assert (timeline.start_text(), timeline.end_text()) == ("00:00", "03:52")
    assert timeline.cut_texts() == [] and timeline.position_text() is None
    assert set(timeline.texts()) == {START, END}

    timeline.set_trim(41.0, 208.0)

    assert timeline.cut_texts() == ["00:41 — Anfang", "03:28 — Ende"]
    assert CUT_START_LABEL == "Anfang" and CUT_END_LABEL == "Ende"
    first = timeline.texts()[CUT_START].rect
    # The time of a point is centred below its marker.
    time_width = text_width(Text.TIME_ACTIVE, "00:41")
    assert first.left() + time_width / 2 == pytest.approx(marker(timeline, 41.0))
    assert_tidy(timeline)

    image = timeline.grab().toImage()
    accent = sum(
        image.pixelColor(x, y).name().upper() == theme.ACCENT
        for x in range(round(first.left()), round(first.left()) + time_width)
        for y in range(image.height())
    )
    assert accent > 20, "the times of the trim points are in the accent colour"


def test_timeline_only_shows_points_that_trim(qapp: QApplication) -> None:
    timeline = make_timeline()

    timeline.set_trim(None, 100.0)
    assert timeline.cut_texts() == ["01:40 — Ende"]

    timeline.set_trim(12.5, None)
    assert timeline.cut_texts() == ["00:12 — Anfang"]

    timeline.set_trim(0.0, 232.0)
    assert timeline.cut_texts() == []

    assert make_timeline(None).end_text() == "--:--"


@pytest.mark.parametrize(
    ("start", "end"), [(1.0, 2.0), (100.0, 101.0), (229.0, 231.0), (0.5, 231.5), (3.0, 229.0)]
)
def test_trim_points_never_overlap_the_edges_or_each_other(
    qapp: QApplication, start: float, end: float
) -> None:
    timeline = make_timeline()

    timeline.set_trim(start, end)

    assert set(timeline.texts()) == {START, END, CUT_START, CUT_END}
    assert len(timeline.cut_texts()) == 2 and timeline.cut_texts()[0].endswith("— Anfang")
    texts = timeline.texts()
    assert texts[START].rect.right() < texts[CUT_START].rect.left()
    assert texts[CUT_START].rect.right() < texts[CUT_END].rect.left()
    assert texts[CUT_END].rect.right() < texts[END].rect.left()
    assert_tidy(timeline)


def test_short_of_room_the_trim_points_first_lose_their_names(qapp: QApplication) -> None:
    roomy = make_timeline(width=330)
    roomy.set_trim(41.0, 208.0)
    assert roomy.cut_texts() == ["00:41 — Anfang", "03:28 — Ende"]
    assert_tidy(roomy)

    tight = make_timeline(width=260)
    tight.set_trim(41.0, 208.0)
    assert tight.cut_texts() == ["00:41", "03:28"], "both times stay, the names go"
    assert_tidy(tight)

    # Only when not even the bare times fit does one of them go.
    cramped = make_timeline(width=170)
    cramped.set_trim(41.0, 208.0)
    assert cramped.cut_texts() == ["00:41"]
    assert_tidy(cramped)

    hopeless = make_timeline(width=120)
    hopeless.set_trim(41.0, 208.0)
    assert hopeless.cut_texts() == []
    assert set(hopeless.texts()) == {START, END}
    assert_tidy(hopeless)


def test_position_stands_below_the_line_in_the_accent_colour(qapp: QApplication) -> None:
    timeline = make_timeline()
    timeline.set_trim(41.0, 208.0)

    timeline.set_position(125.9)

    shown = timeline.texts()[POSITION]
    assert timeline.position_text() == shown.text == "02:05"
    assert shown.rect.center().x() == pytest.approx(marker(timeline, 125.9))
    assert set(timeline.texts()) == {START, END, CUT_START, CUT_END, POSITION}
    assert timeline.cut_texts() == ["00:41 — Anfang", "03:28 — Ende"]
    image = timeline.grab().toImage()
    accent = sum(
        image.pixelColor(x, y).name().upper() == theme.ACCENT
        for x in range(round(shown.rect.left()), round(shown.rect.right()))
        for y in range(image.height())
    )
    assert accent > 20
    assert_tidy(timeline)

    timeline.set_position(None)
    assert timeline.position_text() is None and POSITION not in timeline.texts()

    timeline.set_position(60.0)
    timeline.set_duration(100.0)
    assert timeline.position_text() is None, "another file starts without a position"


def test_edge_times_make_way_for_the_position(qapp: QApplication) -> None:
    timeline = make_timeline()

    timeline.set_position(0.0)  # the markers at the edges, the line on the first one
    texts = timeline.texts()
    assert set(texts) == {POSITION, END}, "00:00 would be under the position"
    assert timeline.position_text() == "00:00"
    assert texts[POSITION].rect.left() >= 0
    assert_tidy(timeline)

    timeline.set_position(232.0)
    texts = timeline.texts()
    assert set(texts) == {START, POSITION}
    assert timeline.position_text() == "03:52"
    assert texts[POSITION].rect.right() <= timeline.width()
    assert_tidy(timeline)

    timeline.set_position(30.0)
    assert set(timeline.texts()) == {START, POSITION, END}, "back as soon as there is room"
    assert_tidy(timeline)


def test_trim_points_make_way_for_the_position(qapp: QApplication) -> None:
    timeline = make_timeline()
    timeline.set_trim(41.0, 208.0)
    at_rest = timeline.texts()[CUT_START].rect.left()

    timeline.set_position(41.0)  # paused right on the start marker

    texts = timeline.texts()
    assert texts[POSITION].rect.center().x() == pytest.approx(marker(timeline, 41.0))
    assert texts[CUT_START].rect.left() != at_rest, "the trim point steps aside"
    # It stays left of the position; there is no room for its name there.
    assert texts[CUT_START].rect.right() < texts[POSITION].rect.left()
    assert timeline.cut_texts() == ["00:41", "03:28 — Ende"]
    assert_tidy(timeline)

    timeline.set_position(207.0)
    assert timeline.texts()[POSITION].rect.center().x() == pytest.approx(marker(timeline, 207.0))
    assert len(timeline.cut_texts()) == 2
    assert_tidy(timeline)

    timeline.set_position(120.0)
    assert timeline.texts()[CUT_START].rect.left() == at_rest, "and returns"


def in_order(timeline: Timeline) -> bool:
    """True if the accent times stand from left to right in the order of their times."""
    texts = timeline.texts()
    kinds = [kind for kind in (CUT_START, POSITION, CUT_END) if kind in texts]
    lefts = [texts[kind].rect.left() for kind in kinds]
    return lefts == sorted(lefts)


def test_times_stand_in_the_order_of_their_positions(qapp: QApplication) -> None:
    # The bug from practice: "00:13 00:10 — Anfang" with the line right of the marker.
    timeline = make_timeline(duration=40.0)
    timeline.set_trim(10.0, 31.0)

    timeline.set_position(13.0)

    texts = timeline.texts()
    assert texts[CUT_START].time == "00:10" and texts[POSITION].time == "00:13"
    assert texts[CUT_START].rect.right() < texts[POSITION].rect.left()
    assert texts[POSITION].rect.right() < texts[CUT_END].rect.left()
    assert texts[POSITION].rect.center().x() == pytest.approx(track_x(timeline.width(), 40.0, 13.0))
    assert_tidy(timeline)

    # Just before the end marker the end stays on the right.
    timeline.set_position(30.0)
    texts = timeline.texts()
    assert texts[POSITION].rect.right() < texts[CUT_END].rect.left()
    assert in_order(timeline)


@pytest.mark.parametrize("width", [150, 230, 320, 500, 868, 1400])
@pytest.mark.parametrize("trim", [(41.0, 208.0), (10.0, 40.0), (200.0, 228.0), (3.0, 229.0)])
def test_times_are_in_order_wherever_the_line_is(
    qapp: QApplication, width: int, trim: tuple[float, float]
) -> None:
    timeline = make_timeline(width=width)
    timeline.set_trim(*trim)
    for step in range(0, 101):
        seconds = trim[0] + (trim[1] - trim[0]) * step / 100
        timeline.set_position(seconds)
        assert in_order(timeline), (seconds, timeline.texts())
        assert_tidy(timeline)


@pytest.mark.parametrize("width", [150, 230, 320, 500, 868, 1400])
def test_timeline_is_tidy_wherever_line_and_markers_are(qapp: QApplication, width: int) -> None:
    timeline = make_timeline(width=width)
    trims = [(None, None), (41.0, 208.0), (1.0, 3.0), (228.0, 231.0), (0.5, None), (None, 231.0)]
    for start, end in trims:
        timeline.set_trim(start, end)
        for position in [None, *range(0, 233, 4), 232.0]:
            timeline.set_position(position)
            assert_tidy(timeline)
            if position is not None:
                shown = timeline.texts()[POSITION]
                wanted = marker(timeline, position) - shown.rect.width() / 2
                furthest = timeline.width() - 2 - shown.rect.width()
                assert shown.rect.left() == pytest.approx(min(max(wanted, 2), furthest))


# --- Player ------------------------------------------------------------------

RATE = 1000


def make_preview(tmp_path: Path, **changes: object) -> Preview:
    """Two seconds of stereo PCM in which every frame carries its own number."""
    path = tmp_path / "vorschau.pcm"
    frames = 2 * RATE
    path.write_bytes(b"".join(struct.pack("<hh", frame, -frame) for frame in range(frames)))
    values: dict[str, object] = {
        "path": path, "sample_rate": RATE, "channels": 2, "frames": frames,
        "start": 10.0, "tempo": 2.0,
    }  # fmt: skip
    return Preview(**{**values, **changes})  # type: ignore[arg-type]


def first_frame(sink: FakeSink) -> int:
    return int(struct.unpack_from("<h", sink.played)[0])


def test_player_plays_and_reports_the_position(
    qapp: QApplication, sinks: list[FakeSink], tmp_path: Path
) -> None:
    preview = make_preview(tmp_path)
    player = Player()
    states: list[bool] = []
    positions: list[float] = []
    player.playingChanged.connect(states.append)
    player.positionChanged.connect(positions.append)
    assert not player.is_playing() and player.position() is None

    player.play(preview)

    (sink,) = sinks
    assert player.is_playing() and states == [True]
    assert (sink.format.sampleRate(), sink.format.channelCount()) == (RATE, 2)
    assert sink.format.sampleFormat() == QAudioFormat.SampleFormat.Int16
    assert player.position() == 10.0, "the position counts in seconds of the source"

    sink.advance(0.5)
    positions.clear()
    wait_until(lambda: bool(positions))

    # Half a second of the preview is one second of the source at double tempo.
    assert positions[-1] == player.position() == 11.0
    assert bytes(sink.played) == preview.path.read_bytes()[: 500 * 4]

    player.stop()
    assert not player.is_playing() and states == [True, False]
    assert player.position() is None


def test_player_starts_at_a_position_and_seeks(
    qapp: QApplication, sinks: list[FakeSink], tmp_path: Path
) -> None:
    player = Player()

    player.play(make_preview(tmp_path), 12.0)
    sinks[-1].advance(0.1)

    assert first_frame(sinks[-1]) == 1000
    assert player.position() == pytest.approx(12.2)

    player.seek(11.0)
    sinks[-1].advance(0.1)

    assert len(sinks) == 2 and first_frame(sinks[-1]) == 500
    assert player.position() == pytest.approx(11.2)

    # A position at the very end or outside the preview: from the beginning.
    player.play(make_preview(tmp_path), 14.0)
    sinks[-1].advance(0.1)
    assert first_frame(sinks[-1]) == 0
    player.stop()

    player.seek(11.0)
    assert not player.is_playing(), "seeking does not start anything"


def test_player_applies_the_normalisation_gain(
    qapp: QApplication, sinks: list[FakeSink], tmp_path: Path
) -> None:
    preview = make_preview(tmp_path, gain_db=-6.0)
    player = Player()

    player.play(preview)
    sinks[-1].advance(1.0)

    part = preview.path.read_bytes()[: 1000 * 4]
    assert bytes(sinks[-1].played) == apply_gain(part, -6.0) != part
    player.stop()


def test_player_finishes_at_the_end(
    qapp: QApplication, sinks: list[FakeSink], tmp_path: Path
) -> None:
    preview = make_preview(tmp_path)
    player = Player()
    finished: list[bool] = []
    player.finished.connect(lambda: finished.append(True))
    player.play(preview, 13.0)

    sinks[-1].advance(0.4)
    assert player.is_playing() and finished == []

    sinks[-1].advance(0.4)  # only 0.1 s were left
    wait_until(lambda: bool(finished))

    assert not player.is_playing()
    assert len(sinks[-1].played) == 500 * 4
    preview.path.unlink()  # the file is closed again

    player.play(make_preview(tmp_path))
    player.stop()
    qapp.processEvents()
    assert finished == [True], "stopping is not finishing"


def test_player_without_audio_output(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def no_device(audio_format: QAudioFormat) -> FakeSink:
        raise PlaybackError("Kein Audiogerät für die Wiedergabe gefunden.")

    monkeypatch.setattr(player_module, "create_sink", no_device)
    player = Player()

    with pytest.raises(PlaybackError, match="Kein Audiogerät"):
        player.play(make_preview(tmp_path))

    assert not player.is_playing()


def test_device_delivers_whole_frames(qapp: QApplication, tmp_path: Path) -> None:
    preview = make_preview(tmp_path)
    device = PcmDevice(preview, first_frame=1990)
    assert device.open(PcmDevice.OpenModeFlag.ReadOnly)

    assert device.remaining() == 40
    assert device.readData(7) == preview.path.read_bytes()[1990 * 4 : 1991 * 4]
    assert len(device.readData(1000)) == 36
    assert device.readData(1000) == b"" and device.remaining() == 0
    device.close()
    assert device.readData(8) == b""


# --- Window: waveform, trim per file, playback -------------------------------


def waveform_shown(window: MainWindow) -> bool:
    return window.waveform.waveform() is not None


def set_trim(window: MainWindow, start: float, end: float) -> None:
    """Drag both markers of the selected file."""
    view = window.waveform
    drag(view, QPoint(view.marker_x(1), MIDDLE), QPoint(round(view.x_at(end)), MIDDLE))
    drag(view, QPoint(view.marker_x(0), MIDDLE), QPoint(round(view.x_at(start)), MIDDLE))


@pytest.mark.ffmpeg
def test_waveform_appears_after_adding_a_file(
    window: MainWindow, make_audio: Callable[..., Path]
) -> None:
    assert window.waveform.message() == "" and window.waveform.duration() is None

    window.add_files([make_audio("Lied.wav", duration=3.0)])
    wait_until(lambda: waveform_shown(window))

    shape = window.waveform.waveform()
    assert shape is not None and shape.duration == pytest.approx(3.0, abs=0.01)
    assert window.waveform.duration() == pytest.approx(3.0, abs=0.01)
    assert window.waveform.trim() == (0.0, window.waveform.duration())
    assert window.timeline.cut_texts() == []
    assert layout_problems(window) == []


@pytest.mark.ffmpeg
def test_file_without_usable_audio_shows_no_waveform(
    window: MainWindow, make_video: Callable[..., Path]
) -> None:
    window.add_files([make_video("Stumm.mp4", duration=1.0, audio=False)])
    wait_until(lambda: window.session.jobs()[0].state is JobState.FAILED)
    wait_until(lambda: window.waveform.message() == UNAVAILABLE)

    assert window.waveform.message() == "KEINE WELLENFORM"
    assert not window.file_header.play_button.isEnabled()
    window.toggle_playback()
    assert not window.is_rendering_preview()


@pytest.mark.ffmpeg
def test_trim_belongs_to_the_file_and_reaches_its_export(
    window: MainWindow, make_audio: Callable[..., Path]
) -> None:
    window.session.set_online_search(False)
    first, second = window.add_files(
        [make_audio("Eins.wav", duration=4.0), make_audio("Zwei.wav", duration=4.0)]
    )
    wait_until(lambda: waveform_shown(window))

    set_trim(window, 1.3, 3.4)

    start, end = window.session.trim(first)
    assert start == pytest.approx(1.3, abs=0.02) and end == pytest.approx(3.4, abs=0.02)
    assert window.timeline.cut_texts() == ["00:01 — Anfang", "00:03 — Ende"]
    assert layout_problems(window) == []

    # The other file has its own markers, and coming back finds them where they were.
    window.select(second)
    wait_until(lambda: waveform_shown(window))
    assert window.waveform.trim() == (0.0, window.waveform.duration())
    assert window.timeline.cut_texts() == [] and window.session.trim(second) == (None, None)
    window.select(first)
    assert window.waveform.trim() == (start, end)
    assert window.timeline.cut_texts() == ["00:01 — Anfang", "00:03 — Ende"]

    window.export_tab.format_buttons[AudioFormat.FLAC].click()
    window.main_button.click()
    wait_until(lambda: window.queue_panel.heading.status.text() == "FERTIG")

    jobs = {job.id: job for job in window.session.jobs()}
    assert (jobs[first].settings.start, jobs[first].settings.end) == (start, end)
    assert (jobs[second].settings.start, jobs[second].settings.end) == (None, None)
    outputs = {job_id: job.output for job_id, job in jobs.items()}
    assert outputs[first] is not None and outputs[second] is not None
    assert probe(outputs[first]).duration == pytest.approx(end - start, abs=0.01)
    assert probe(outputs[second]).duration == pytest.approx(4.0, abs=0.01)
    # Converting changed nothing about what is shown.
    assert window.waveform.trim() == (start, end)


@pytest.mark.ffmpeg
def test_markers_back_at_the_edges_mean_no_trim(
    window: MainWindow, make_audio: Callable[..., Path]
) -> None:
    (job_id,) = window.add_files([make_audio("Lied.wav", duration=4.0)])
    wait_until(lambda: waveform_shown(window))
    set_trim(window, 1.0, 3.0)

    view = window.waveform
    drag(view, QPoint(view.marker_x(0), MIDDLE), QPoint(0, MIDDLE))
    drag(view, QPoint(view.marker_x(1), MIDDLE), QPoint(view.width(), MIDDLE))

    assert window.session.trim(job_id) == (None, None)
    assert window.timeline.cut_texts() == []


@pytest.mark.ffmpeg
def test_play_button_and_space_start_and_stop_the_preview(
    window: MainWindow, sinks: list[FakeSink], make_audio: Callable[..., Path]
) -> None:
    button = window.file_header.play_button
    (job_id,) = window.add_files([make_audio("Lied.wav", duration=4.0)])
    wait_until(lambda: waveform_shown(window))
    assert button.icon_shown() is Icon.PLAY and window.waveform.position() is None

    button.click()
    assert window.is_rendering_preview(), "the preview is rendered in the background first"
    assert button.icon_shown() is Icon.DOTS and button.is_animating(), "the dots hop"
    wait_until(window.player.is_playing)
    assert not button.is_animating()

    preview = window.player.preview()
    assert preview is not None and preview.duration == pytest.approx(4.0, abs=0.01)
    assert button.icon_shown() is Icon.STOP and not window.is_rendering_preview()
    assert (sinks[-1].format.sampleRate(), sinks[-1].format.channelCount()) == (44100, 2)

    sinks[-1].advance(1.5)
    wait_until(lambda: window.waveform.position() == pytest.approx(1.5, abs=0.01))
    assert bytes(sinks[-1].played) == preview.path.read_bytes()[: len(sinks[-1].played)]

    QTest.keyClick(window, Qt.Key.Key_Space)
    assert not window.player.is_playing() and button.icon_shown() is Icon.PLAY
    assert window.waveform.position() == pytest.approx(1.5, abs=0.01), "the line stays"

    # Space again: on from where it stopped, without rendering anew.
    QTest.keyClick(window, Qt.Key.Key_Space)
    assert window.player.is_playing() and window.player.preview() is preview
    assert len(sinks) == 2
    sinks[-1].advance(1.0)
    wait_until(lambda: window.waveform.position() == pytest.approx(2.5, abs=0.01))

    sinks[-1].advance(5.0)  # to the end
    wait_until(lambda: not window.player.is_playing())
    assert button.icon_shown() is Icon.PLAY
    assert window.waveform.position() is None
    assert window.session.cached_preview(job_id) is preview


@pytest.mark.ffmpeg
def test_space_in_a_text_field_is_a_space(
    window: MainWindow, make_audio: Callable[..., Path]
) -> None:
    window.session.set_online_search(False)
    window.add_files([make_audio("Lied.wav", duration=1.0)])
    wait_until(lambda: window.metadata_tab.fields["title"].isEnabled())
    window.tab_bar.setCurrentIndex(1)
    field = window.metadata_tab.fields["title"]
    field.setFocus()
    field.clear()

    QTest.keyClicks(field, "Blaue Stunde")

    assert field.text() == "Blaue Stunde"
    assert not window.is_rendering_preview() and not window.player.is_playing()


@pytest.mark.ffmpeg
def test_preview_has_the_trim_and_the_tempo_of_the_export(
    window: MainWindow, sinks: list[FakeSink], make_audio: Callable[..., Path]
) -> None:
    (job_id,) = window.add_files([make_audio("Lied.wav", duration=4.0)])
    wait_until(lambda: waveform_shown(window))
    set_trim(window, 1.0, 3.0)
    start, end = window.session.trim(job_id)
    assert start is not None and end is not None
    window.export_tab.tempo_dial.setTempo(2.0)

    window.toggle_playback()
    wait_until(window.player.is_playing)

    preview = window.player.preview()
    assert preview is not None
    assert (preview.start, preview.tempo) == (start, 2.0)
    assert preview.duration == pytest.approx((end - start) / 2.0, abs=0.01)
    assert window.waveform.position() == pytest.approx(start), "the line starts at the marker"

    # A quarter of a second later the tape is half a second further.
    sinks[-1].advance(0.25)
    wait_until(lambda: window.waveform.position() == pytest.approx(start + 0.5, abs=0.01))

    window.export_tab.format_buttons[AudioFormat.FLAC].click()
    window.toggle_playback()
    window.main_button.click()
    wait_until(lambda: window.queue_panel.heading.status.text() == "FERTIG")
    output = window.session.job(job_id).output
    assert output is not None
    assert probe(output).duration == pytest.approx(preview.duration, abs=0.001)


@pytest.mark.ffmpeg
def test_changed_settings_stop_playback_and_render_anew(
    window: MainWindow, sinks: list[FakeSink], make_audio: Callable[..., Path]
) -> None:
    window.add_files([make_audio("Lied.wav", duration=4.0)])
    wait_until(lambda: waveform_shown(window))
    window.toggle_playback()
    wait_until(window.player.is_playing)
    first = window.player.preview()
    assert first is not None and first.gain_db == 0.0

    window.export_tab.format_buttons[AudioFormat.OGG].click()
    window.export_tab.quality_buttons[128].click()
    assert window.player.is_playing(), "format and quality cannot be heard in the preview"

    window.export_tab.normalize_switch.click()
    assert not window.player.is_playing()

    window.toggle_playback()
    assert window.is_rendering_preview()
    wait_until(window.player.is_playing)
    second = window.player.preview()
    assert second is not None and second is not first
    assert second.gain_db != 0.0, "normalisation reaches the player as a gain"
    sinks[-1].advance(0.5)
    part = second.path.read_bytes()[: len(sinks[-1].played)]
    assert bytes(sinks[-1].played) == apply_gain(part, second.gain_db)

    window.export_tab.tempo_dial.setTempo(0.75)
    assert not window.player.is_playing()

    window.toggle_playback()
    wait_until(window.player.is_playing)
    set_trim(window, 1.0, 3.0)
    assert not window.player.is_playing(), "moving a marker stops the preview"


@pytest.mark.ffmpeg
def test_click_into_the_waveform_sets_the_position(
    window: MainWindow, sinks: list[FakeSink], make_audio: Callable[..., Path]
) -> None:
    window.add_files([make_audio("Lied.wav", duration=4.0)])
    wait_until(lambda: waveform_shown(window))
    view = window.waveform

    click(view, view.x_at(2.0))

    assert view.position() == pytest.approx(2.0, abs=0.02)
    assert not window.player.is_playing() and not window.is_rendering_preview()

    window.toggle_playback()
    wait_until(window.player.is_playing)
    sinks[-1].advance(0.5)
    wait_until(lambda: view.position() == pytest.approx(2.5, abs=0.03))

    # While playing, a click jumps there and playback goes on.
    click(view, view.x_at(1.0))
    assert window.player.is_playing() and len(sinks) == 2
    sinks[-1].advance(0.25)
    wait_until(lambda: view.position() == pytest.approx(1.25, abs=0.03))

    # A marker dragged past the position takes the line away.
    drag(view, QPoint(view.marker_x(0), MIDDLE), QPoint(round(view.x_at(3.0)), MIDDLE))
    assert view.position() is None and not window.player.is_playing()


@pytest.mark.ffmpeg
def test_selecting_another_file_stops_and_forgets_the_position(
    window: MainWindow, sinks: list[FakeSink], make_audio: Callable[..., Path]
) -> None:
    window.session.set_online_search(False)
    first, second = window.add_files(
        [make_audio("Eins.wav", duration=2.0), make_audio("Zwei.wav", duration=3.0)]
    )
    wait_until(lambda: waveform_shown(window))
    window.toggle_playback()
    wait_until(window.player.is_playing)
    sinks[-1].advance(0.5)
    wait_until(lambda: window.waveform.position() is not None)

    window.select(second)

    assert not window.player.is_playing()
    assert window.waveform.position() is None
    assert window.waveform.duration() == pytest.approx(3.0, abs=0.01)

    window.toggle_playback()
    wait_until(window.player.is_playing)
    preview = window.player.preview()
    assert preview is not None and preview.duration == pytest.approx(3.0, abs=0.01)


@pytest.mark.ffmpeg
def test_cancelled_and_failed_previews(
    window: MainWindow,
    sinks: list[FakeSink],
    make_audio: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Waits for events, not for time: the rendering is held at a gate until the click
    that gives it up has happened, so the order is the same on every machine."""
    warnings: list[str] = []
    monkeypatch.setattr(window, "_warn", warnings.append)
    source = make_audio("Lied.wav", duration=2.0)
    (job_id,) = window.add_files([source])
    wait_until(lambda: waveform_shown(window))
    button = window.file_header.play_button

    entered, release, returned = threading.Event(), threading.Event(), threading.Event()
    real_render = session_module.render_preview

    def gated_render(*args: object, **kwargs: Any) -> Preview:
        entered.set()
        if not release.wait(60):  # only against hanging forever if the test breaks
            raise AssertionError("the test never released the rendering")
        try:
            return real_render(*args, **kwargs)  # type: ignore[arg-type]
        finally:
            returned.set()

    monkeypatch.setattr(session_module, "render_preview", gated_render)

    # A second click while the preview is rendered gives it up.
    button.click()
    wait_until(entered.is_set)
    button.click()
    assert not window.is_rendering_preview() and button.icon_shown() is Icon.PLAY
    release.set()
    wait_until(returned.is_set)
    QApplication.processEvents()  # whatever the worker sent has arrived now
    assert window.session.cached_preview(job_id) is None, "a given-up preview is not kept"
    assert not window.player.is_playing() and sinks == []

    # The given-up rendering never started ffmpeg, so nothing holds the file.
    source.unlink()
    button.click()
    wait_until(lambda: bool(warnings))

    assert "ffmpeg ist fehlgeschlagen" in warnings[0]
    assert not window.is_rendering_preview() and not window.player.is_playing()
    assert button.icon_shown() is Icon.PLAY


@pytest.mark.ffmpeg
def test_missing_audio_output_is_reported(
    window: MainWindow, make_audio: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_device(audio_format: QAudioFormat) -> FakeSink:
        raise PlaybackError("Kein Audiogerät für die Wiedergabe gefunden.")

    warnings: list[str] = []
    monkeypatch.setattr(window, "_warn", warnings.append)
    monkeypatch.setattr(player_module, "create_sink", no_device)
    window.add_files([make_audio("Lied.wav", duration=1.0)])
    wait_until(lambda: waveform_shown(window))

    window.toggle_playback()
    wait_until(lambda: bool(warnings))

    assert warnings == ["Kein Audiogerät für die Wiedergabe gefunden."]
    assert not window.player.is_playing()
    assert window.file_header.play_button.icon_shown() is Icon.PLAY


@pytest.mark.ffmpeg
def test_without_audio_device_the_real_sink_reports_instead_of_hanging(
    window: MainWindow, make_audio: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """As on a machine without sound card (GitHub's runners): the real create_sink,
    not a fake one, finds no output and the window says so; nothing waits for it."""

    class NoDevices:
        @staticmethod
        def defaultAudioOutput() -> QAudioDevice:  # noqa: N802
            return QAudioDevice()  # a null device: there is none

    warnings: list[str] = []
    monkeypatch.setattr(window, "_warn", warnings.append)
    monkeypatch.setattr(player_module, "create_sink", REAL_CREATE_SINK)
    monkeypatch.setattr(player_module, "QMediaDevices", NoDevices)
    window.add_files([make_audio("Lied.wav", duration=1.0)])
    wait_until(lambda: waveform_shown(window))

    window.toggle_playback()
    wait_until(lambda: bool(warnings))

    assert warnings == ["Kein Audiogerät für die Wiedergabe gefunden."]
    assert not window.player.is_playing() and not window.is_rendering_preview()
    assert window.file_header.play_button.icon_shown() is Icon.PLAY


# --- Window: restart, time at the line, vocal removal ------------------------

CENTRE_AND_LEFT = (
    "sine=frequency=440:duration=3[c];sine=frequency=1000:duration=3[s];"
    "[c][s]amerge=inputs=2,pan=stereo|c0=c0+c1|c1=c0[out0]"
)
"""440 Hz in the centre (both channels) plus 1000 Hz only on the left."""


def frequency(preview: Preview) -> float:
    """Frequency of a pure tone in the right channel, from its upward zero crossings."""
    data = preview.path.read_bytes()
    count = len(data) // 2
    channel = struct.unpack(f"<{count}h", data)[1 :: preview.channels][: preview.sample_rate]
    crossings = sum(1 for a, b in zip(channel, channel[1:], strict=False) if a < 0 <= b)
    return crossings / (len(channel) / preview.sample_rate)


def test_restart_button_sits_left_of_the_play_button(window: MainWindow) -> None:
    restart, play = window.file_header.restart_button, window.file_header.play_button

    assert restart.icon_shown() is Icon.RESTART
    assert restart.size() == play.size()
    assert restart.geometry().right() < play.geometry().left()
    assert restart.y() == play.y()
    assert not restart.isEnabled() and not play.isEnabled(), "no file yet"
    assert "Pos1" in restart.toolTip()
    assert layout_problems(window) == []

    window.restart_playback()  # nothing to play: nothing happens
    assert not window.is_rendering_preview() and not window.player.is_playing()


@pytest.mark.ffmpeg
def test_restart_jumps_to_the_start_marker_and_plays(
    window: MainWindow, sinks: list[FakeSink], make_audio: Callable[..., Path]
) -> None:
    restart = window.file_header.restart_button
    (job_id,) = window.add_files([make_audio("Lied.wav", duration=6.0)])
    wait_until(lambda: waveform_shown(window))
    assert restart.isEnabled()
    set_trim(window, 1.5, 5.0)
    start, _ = window.session.trim(job_id)
    assert start is not None

    # Nothing rendered yet: the click renders and then plays from the marker.
    restart.click()
    assert window.is_rendering_preview()
    wait_until(window.player.is_playing)
    assert window.waveform.position() == pytest.approx(start)

    # While playing: back to the marker, and it keeps playing.
    sinks[-1].advance(2.0)
    wait_until(lambda: window.waveform.position() == pytest.approx(start + 2.0, abs=0.02))
    restart.click()
    assert window.player.is_playing() and len(sinks) == 2
    assert window.waveform.position() == pytest.approx(start)
    sinks[-1].advance(0.5)
    wait_until(lambda: window.waveform.position() == pytest.approx(start + 0.5, abs=0.02))
    preview = window.player.preview()
    assert preview is not None
    assert bytes(sinks[-1].played) == preview.path.read_bytes()[: len(sinks[-1].played)]

    # Paused somewhere: Pos1 starts from the marker again, at once.
    window.toggle_playback()
    assert not window.player.is_playing()
    assert window.waveform.position() == pytest.approx(start + 0.5, abs=0.02)
    QTest.keyClick(window, Qt.Key.Key_Home)
    assert window.player.is_playing() and len(sinks) == 3
    assert window.waveform.position() == pytest.approx(start)
    assert window.file_header.play_button.icon_shown() is Icon.STOP


@pytest.mark.ffmpeg
def test_pos1_in_a_text_field_moves_the_cursor(
    window: MainWindow, make_audio: Callable[..., Path]
) -> None:
    window.session.set_online_search(False)
    window.add_files([make_audio("Lied.wav", duration=1.0)])
    wait_until(lambda: window.metadata_tab.fields["title"].isEnabled())
    window.tab_bar.setCurrentIndex(1)
    field = window.metadata_tab.fields["title"]
    field.setFocus()
    field.setText("Stunde")

    QTest.keyClick(field, Qt.Key.Key_Home)
    QTest.keyClicks(field, "Blaue ")

    assert field.text() == "Blaue Stunde"
    assert not window.is_rendering_preview() and not window.player.is_playing()


@pytest.mark.ffmpeg
def test_times_at_the_line_are_those_of_the_original_at_any_tempo(
    window: MainWindow, sinks: list[FakeSink], make_audio: Callable[..., Path]
) -> None:
    (job_id,) = window.add_files([make_audio("Lied.wav", duration=8.0)])
    wait_until(lambda: waveform_shown(window))
    set_trim(window, 2.4, 7.0)
    window.export_tab.tempo_dial.setTempo(2.0)
    assert window.waveform.position_text() is None and window.timeline.position_text() is None

    window.toggle_playback()
    wait_until(window.player.is_playing)
    assert window.waveform.position_text() == window.timeline.position_text() == "00:02"

    # One second of listening at double tempo is two seconds of the song.
    sinks[-1].advance(1.0)
    wait_until(lambda: window.waveform.position_text() == "00:04")

    assert window.timeline.position_text() == "00:04"
    line = window.waveform.x_at(window.waveform.position() or 0.0)
    top = window.waveform.position_label_rect()
    below = window.timeline.texts()[POSITION].rect
    assert top is not None
    assert top.center().x() == pytest.approx(line) == pytest.approx(below.center().x())
    assert_tidy(window.timeline)
    assert layout_problems(window) == []

    # Paused: both times stay where the line stays.
    window.toggle_playback()
    assert not window.player.is_playing()
    assert window.waveform.position_text() == window.timeline.position_text() == "00:04"

    # At half tempo the same: the song's time, not the listening time.
    window.export_tab.tempo_dial.setTempo(0.5)
    window.restart_playback()
    wait_until(window.player.is_playing)
    sinks[-1].advance(2.0)
    wait_until(lambda: window.timeline.position_text() == "00:03")
    assert window.waveform.position_text() == "00:03"

    sinks[-1].advance(60.0)  # to the end
    wait_until(lambda: not window.player.is_playing())
    assert window.waveform.position_text() is None and window.timeline.position_text() is None
    assert window.session.trim(job_id)[0] is not None


@pytest.mark.ffmpeg
def test_times_at_the_line_with_the_markers_at_the_edges(
    window: MainWindow, sinks: list[FakeSink], make_audio: Callable[..., Path]
) -> None:
    window.add_files([make_audio("Lied.wav", duration=8.0)])
    wait_until(lambda: waveform_shown(window))
    view, timeline = window.waveform, window.timeline

    window.toggle_playback()
    wait_until(window.player.is_playing)

    # The line stands on the start marker at the very edge.
    assert view.position() == 0.0
    assert view.position_text() == timeline.position_text() == "00:00"
    top = view.position_label_rect()
    assert top is not None and top.left() >= theme.POSITION_LABEL_INSET
    assert set(timeline.texts()) == {POSITION, END}, "the file's 00:00 gives way"
    assert timeline.texts()[POSITION].rect.left() >= 0
    assert_tidy(timeline)
    assert layout_problems(window) == []

    sinks[-1].advance(3.0)
    wait_until(lambda: timeline.position_text() == "00:03")
    assert set(timeline.texts()) == {START, POSITION, END}
    assert_tidy(timeline)

    # And on the end marker at the other edge.
    window.toggle_playback()
    click(view, view.width() - 2)
    assert view.position() == view.duration()
    assert view.position_text() == timeline.position_text() == "00:08"
    top = view.position_label_rect()
    assert top is not None and top.right() <= view.width() - theme.POSITION_LABEL_INSET
    assert set(timeline.texts()) == {START, POSITION}
    assert timeline.texts()[POSITION].rect.right() <= timeline.width()
    assert_tidy(timeline)
    assert layout_problems(window) == []


@pytest.mark.ffmpeg
def test_vocal_removal_reaches_preview_and_export(
    window: MainWindow, sinks: list[FakeSink], make_audio: Callable[..., Path]
) -> None:
    window.session.set_online_search(False)
    (job_id,) = window.add_files([make_audio("Stereo.wav", lavfi=CENTRE_AND_LEFT)])
    wait_until(lambda: waveform_shown(window))
    window.toggle_playback()
    wait_until(window.player.is_playing)
    with_voice = window.player.preview()
    assert with_voice is not None and frequency(with_voice) == pytest.approx(440, abs=3)

    window.export_tab.vocals_switch.click()

    assert not window.player.is_playing(), "what was heard no longer fits"
    assert not window.export_tab.vocals_hint.isVisible(), "a stereo file needs no hint"
    window.toggle_playback()
    assert window.is_rendering_preview()
    wait_until(window.player.is_playing)
    without = window.player.preview()
    # The centre (440 Hz) is gone, what was only on the left (1000 Hz) stays.
    assert without is not None and frequency(without) == pytest.approx(1000, abs=3)
    window.toggle_playback()

    window.export_tab.format_buttons[AudioFormat.WAV].click()
    window.main_button.click()
    wait_until(lambda: window.queue_panel.heading.status.text() == "FERTIG")

    job = window.session.job(job_id)
    assert job.settings.remove_vocals and job.output is not None and job.notices == ()
    with wave.open(str(job.output), "rb") as reader:
        exported = reader.readframes(reader.getnframes())
    assert exported == without.path.read_bytes(), "the export is what the preview played"


@pytest.mark.ffmpeg
def test_mono_file_gets_a_hint_and_is_converted_as_it_is(
    window: MainWindow, sinks: list[FakeSink], make_audio: Callable[..., Path]
) -> None:
    window.session.set_online_search(False)
    mono, stereo = window.add_files(
        [make_audio("Mono.wav", duration=1.0, channels=1), make_audio("Stereo.wav", duration=1.0)]
    )
    wait_until(lambda: waveform_shown(window))
    hint = window.export_tab.vocals_hint
    assert not hint.isVisible()

    window.export_tab.vocals_switch.click()

    assert hint.isVisible() and hint.text() == "Mono: nicht möglich"
    assert "ohne die Gesangsentfernung" in hint.toolTip()
    assert layout_problems(window) == []

    # The preview of the mono file plays, simply without the effect.
    window.toggle_playback()
    wait_until(window.player.is_playing)
    preview = window.player.preview()
    assert preview is not None and preview.channels == 1
    assert preview.notices == (
        "Mono: Gesang entfernen nicht möglich, Mono.wav ohne Effekt konvertiert.",
    )
    window.toggle_playback()

    window.select(stereo)
    wait_until(lambda: waveform_shown(window))
    assert not hint.isVisible()
    window.select(mono)
    assert hint.isVisible()

    window.export_tab.format_buttons[AudioFormat.FLAC].click()
    window.main_button.click()
    wait_until(lambda: window.queue_panel.heading.status.text() == "FERTIG")

    jobs = {job.id: job for job in window.session.jobs()}
    assert jobs[mono].state is JobState.DONE and jobs[mono].output is not None
    assert jobs[mono].notices == (
        "Mono: Gesang entfernen nicht möglich, Mono.wav ohne Effekt konvertiert.",
    )
    assert jobs[stereo].output is not None and jobs[stereo].notices == ()
