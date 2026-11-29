"""The button "Ausschnitt": the part between the markers becomes a row of its own."""

from collections.abc import Callable
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtGui import QColor
from support import FakeSink, drag, layout_problems, wait_until

from tonspur.core.formats import AudioFormat
from tonspur.core.jobs import ExportSettings, JobSnapshot, JobState
from tonspur.core.metadata import Tags, read_tags
from tonspur.core.probe import probe
from tonspur.gui import theme
from tonspur.gui.queue_panel import QueuePanel, clip_label
from tonspur.gui.session import CoverOrigin
from tonspur.gui.theme import Text
from tonspur.gui.widgets import DashedButton, text_width
from tonspur.gui.window import MainWindow

MIDDLE = 60
START, END = 10.5, 31.5  # in a file of 40 s; shown and named as 00:10 and 00:31


def set_trim(window: MainWindow, start: float, end: float) -> None:
    """Drag both markers of the selected file."""
    view = window.waveform
    drag(view, QPoint(view.marker_x(1), MIDDLE), QPoint(round(view.x_at(end)), MIDDLE))
    drag(view, QPoint(view.marker_x(0), MIDDLE), QPoint(round(view.x_at(start)), MIDDLE))


def add(window: MainWindow, *files: Path) -> list[int]:
    ids = window.add_files(list(files))
    wait_until(lambda: window.waveform.waveform() is not None)
    wait_until(lambda: all(window.session.metadata(job_id).loaded for job_id in ids))
    return ids


def row_names(window: MainWindow) -> list[str]:
    rows = window.queue_panel.list.rows
    return [rows.row_name(index) for index in range(rows.row_count())]


def snapshot(job_id: int, name: str, parent: int | None = None) -> JobSnapshot:
    return JobSnapshot(
        id=job_id,
        source=Path(name),
        settings=ExportSettings(AudioFormat.MP3, start=10.0, end=31.0),
        state=JobState.READY,
        progress=0.0,
        info=None,
        output=None,
        error=None,
        parent=parent,
    )


def test_clip_label() -> None:
    assert clip_label((10.2, 31.9), 40.0) == "Ausschnitt 00:10–00:31"
    assert clip_label((None, 31.0), 40.0) == "Ausschnitt 00:00–00:31"
    assert clip_label((10.0, None), 3725.0) == "Ausschnitt 00:10–1:02:05"
    assert clip_label((10.0, None), None) == "Ausschnitt 00:10"


def test_button_stands_below_the_add_button_in_the_same_style(window: MainWindow) -> None:
    panel = window.queue_panel
    button, add_button = panel.clip_button, panel.add_button

    assert button.text() == "Ausschnitt" and isinstance(button, DashedButton)
    assert type(button) is type(add_button) and button.size() == add_button.size()
    assert button.geometry().left() == add_button.geometry().left()
    assert button.geometry().top() == add_button.geometry().bottom() + 1 + 8
    assert not button.isEnabled(), "nothing is selected"
    assert window.make_clip() is None

    # The scissors are drawn in front of the text, paler while the button is off.
    def darkest(left: int, right: int) -> int:
        image = button.grab().toImage()
        return min(
            image.pixelColor(x, y).lightness()
            for x in range(left, right)
            for y in range(12, button.height() - 12)
        )

    surface = QColor(theme.SURFACE).lightness()
    off = darkest(60, 90), darkest(90, button.width() - 60)
    assert off[0] < surface and off[1] < surface, "icon and text"
    button.setEnabled(True)
    on = darkest(60, 90), darkest(90, button.width() - 60)
    button.setEnabled(False)
    assert on[0] < off[0] and on[1] < off[1]
    assert layout_problems(window) == []


def test_clip_rows_are_indented_and_not_numbered(qapp: object) -> None:
    panel = QueuePanel()
    panel.resize(theme.QUEUE_WIDTH, 400)
    jobs = [snapshot(1, "Eins.wav"), snapshot(3, "Eins.wav", parent=1), snapshot(2, "Zwei.wav")]

    panel.set_jobs(jobs, 1, {3: (12.0, 20.0)})

    rows = panel.list.rows
    assert [rows.row_name(index) for index in range(3)] == [
        "Eins.wav", "Ausschnitt 00:12–00:20", "Zwei.wav",
    ]  # fmt: skip
    assert [rows.is_clip_row(index) for index in range(3)] == [False, True, False]
    assert rows.name_x(1) > rows.name_x(0) == rows.name_x(2)
    assert panel.heading.count.text() == "3"
    # Without current markers the name comes from the settings of the job.
    panel.set_jobs(jobs, 1)
    assert rows.row_name(1) == "Ausschnitt 00:10–00:31"
    # Numbers only count the originals: "02" stands in the third row, none in the second.
    rows.resize(theme.QUEUE_WIDTH - 2, 3 * theme.QUEUE_ROW_HEIGHT)
    image = rows.grab().toImage()

    def ink(row: int, left: int, right: int) -> bool:
        top = row * theme.QUEUE_ROW_HEIGHT
        return any(
            image.pixelColor(x, y).name().upper() not in (theme.RECESS, theme.ACCENT_SOFT)
            for x in range(left, right)
            for y in range(top + 8, top + theme.QUEUE_ROW_HEIGHT - 8)
        )

    assert not ink(1, 10, 32) and ink(2, 10, 32)
    assert not ink(1, 32, rows.name_x(1) - 2), "indented"
    assert ink(1, rows.name_x(1), rows.name_x(1) + 14), "scissors"
    # The times are shown in full, nothing is shortened.
    assert text_width(Text.ROW, "1:02:05–1:12:05") <= rows.width() - rows.name_x(1) - 20 - 46


@pytest.mark.ffmpeg
def test_button_needs_markers_that_cut(window: MainWindow, make_audio: Callable[..., Path]) -> None:
    button = window.queue_panel.clip_button
    (job_id,) = add(window, make_audio("Lied.wav", duration=40.0))
    assert not button.isEnabled(), "the markers span the whole file"

    set_trim(window, START, END)
    assert button.isEnabled()

    view = window.waveform
    drag(view, QPoint(view.marker_x(0), MIDDLE), QPoint(0, MIDDLE))
    assert button.isEnabled(), "the end still cuts"
    drag(view, QPoint(view.marker_x(1), MIDDLE), QPoint(view.width(), MIDDLE))
    assert not button.isEnabled() and window.session.trim(job_id) == (None, None)


@pytest.mark.ffmpeg
def test_click_puts_the_clip_below_its_original(
    window: MainWindow, make_audio: Callable[..., Path]
) -> None:
    window.session.set_online_search(False)
    first, second = add(
        window, make_audio("Eins.wav", duration=40.0), make_audio("Zwei.wav", duration=40.0)
    )
    set_trim(window, START, END)
    trim = window.session.trim(first)

    window.queue_panel.clip_button.click()

    jobs = window.session.jobs()
    clip = jobs[1]
    assert [job.id for job in jobs] == [first, clip.id, second]
    assert clip.parent == first and clip.source == jobs[0].source
    assert clip.state is JobState.READY
    assert row_names(window) == ["Eins.wav", "Ausschnitt 00:10–00:31", "Zwei.wav"]
    assert window.queue_panel.list.rows.is_clip_row(1)
    assert window.queue_panel.heading.count.text() == "3"
    assert window.main_button.text() == "3 Dateien konvertieren"
    # The clip has the markers, the original is whole again and stays selected.
    assert window.session.trim(clip.id) == trim
    assert window.session.trim(first) == (None, None)
    assert window.selected_job() == first
    assert window.waveform.trim() == (0.0, window.waveform.duration())
    assert window.timeline.cut_texts() == []
    assert not window.queue_panel.clip_button.isEnabled()
    assert layout_problems(window) == []

    # A second clip of the same file comes after the first one.
    set_trim(window, 2.5, 8.5)
    other = window.make_clip()
    assert [job.id for job in window.session.jobs()] == [first, clip.id, other, second]
    assert row_names(window)[1:3] == ["Ausschnitt 00:10–00:31", "Ausschnitt 00:02–00:08"]
    wait_until(lambda: layout_problems(window) == [])


@pytest.mark.ffmpeg
def test_clip_is_selected_played_and_changed_like_a_file(
    window: MainWindow, make_audio: Callable[..., Path], sinks: list[FakeSink]
) -> None:
    window.session.set_online_search(False)
    (job_id,) = add(window, make_audio("Lied.wav", duration=40.0))
    set_trim(window, START, END)
    clip = window.make_clip()
    assert clip is not None

    window.select(clip)

    start, end = window.waveform.trim()
    assert start == pytest.approx(START, abs=0.05) and end == pytest.approx(END, abs=0.05)
    assert window.waveform.waveform() is window.session.waveform(job_id), "shared, not recomputed"
    assert window.timeline.cut_texts() == ["00:10 — Anfang", "00:31 — Ende"]
    assert window.queue_panel.list.rows.status_text(1) == "gewählt"
    assert not window.queue_panel.clip_button.isEnabled(), "a clip is not cut again"
    assert window.make_clip() is None

    # Listening: the preview is that of the clip.
    window.toggle_playback()
    wait_until(window.player.is_playing)
    preview = window.player.preview()
    assert preview is not None and preview.start == pytest.approx(START, abs=0.05)
    assert preview.frames / preview.sample_rate == pytest.approx(END - START, abs=0.1)
    sinks[-1].advance(2.0)
    wait_until(lambda: window.timeline.position_text() == "00:12")
    window.toggle_playback()

    # Its markers can still be moved; the name of the row follows.
    view = window.waveform
    drag(view, QPoint(view.marker_x(1), MIDDLE), QPoint(round(view.x_at(25.5)), MIDDLE))
    assert window.session.trim(clip)[1] == pytest.approx(25.5, abs=0.05)
    assert row_names(window) == ["Lied.wav", "Ausschnitt 00:10–00:25"]
    assert not window.player.is_playing()

    # The original kept its whole length.
    window.select(job_id)
    assert window.waveform.trim() == (0.0, window.waveform.duration())
    window.select(clip)
    assert window.timeline.cut_texts() == ["00:10 — Anfang", "00:25 — Ende"]
    assert layout_problems(window) == []


@pytest.mark.ffmpeg
def test_clip_takes_tags_and_cover_of_the_original_and_is_exported(
    window: MainWindow, make_audio: Callable[..., Path]
) -> None:
    window.session.set_online_search(False)
    source = make_audio(
        "Lied Ä.mp3", duration=40.0, tags={"title": "Alt", "artist": "Wir"}, cover=True
    )
    (job_id,) = add(window, source)
    window.session.edit_tags(job_id, Tags("Wir", "Neu", "Platte", "1987"))
    set_trim(window, START, END)

    clip = window.make_clip()

    assert clip is not None
    entry, origin = window.session.metadata(clip), window.session.metadata(job_id)
    assert entry.loaded and entry.tags == Tags("Wir", "Neu", "Platte", "1987")
    assert entry.cover is not None and entry.cover == origin.cover
    assert entry.cover_origin is CoverOrigin.SOURCE
    # From here on the clip is on its own.
    window.session.edit_tags(clip, Tags("Wir", "Neu (Auszug)", "Platte", "1987"))
    assert origin.tags.title == "Neu"
    window.select(clip)
    assert window.metadata_tab.tags().title == "Neu (Auszug)"

    window.export_tab.format_buttons[AudioFormat.FLAC].click()
    window.export_tab.apply_button.click()
    window.main_button.click()
    wait_until(lambda: window.queue_panel.heading.status.text() == "FERTIG")

    whole, cut = (job.output for job in window.session.jobs())
    assert whole == source.with_suffix(".flac")
    assert cut == source.with_name("Lied Ä – Ausschnitt 00.10–00.31.flac")
    assert whole is not None and cut is not None
    assert probe(whole).duration == pytest.approx(40.0, abs=0.1)
    assert probe(cut).duration == pytest.approx(END - START, abs=0.1)
    assert read_tags(cut).title == "Neu (Auszug)" and read_tags(whole).title == "Neu"
    assert probe(cut).cover is not None
    assert window.queue_panel.list.rows.status_text(0) == "fertig"
