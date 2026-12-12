"""The hopping dots of work in progress, finished rows with notices, tooltips."""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtGui import QColor, QContextMenuEvent, QHelpEvent, QImage
from PySide6.QtWidgets import QApplication, QLabel, QToolTip, QWidgetAction
from support import wait_until

from tonspur.core.formats import AudioFormat
from tonspur.core.jobs import ExportSettings, JobSnapshot, JobState
from tonspur.gui import theme, widgets
from tonspur.gui.queue_panel import QueuePanel
from tonspur.gui.widgets import BOUNCE_INTERVAL_MS, BOUNCE_STEPS, Icon, RoundButton, dot_lift
from tonspur.gui.window import MainWindow

MONO = "Mono: Gesang entfernen nicht möglich, Lied.wav ohne Effekt konvertiert."
LIMIT = "Normalisierung begrenzt: Lied.wav bleibt leiser als −14 LUFS."


def snapshot(job_id: int, name: str, state: JobState, **changes: object) -> JobSnapshot:
    job = JobSnapshot(
        id=job_id,
        source=Path("D:/Musik") / name,
        settings=ExportSettings(AudioFormat.MP3),
        state=state,
        progress=0.0,
        info=None,
        output=None,
        error=None,
    )
    return replace(job, **changes)  # type: ignore[arg-type]


def picture(widget: object) -> QImage:
    return widget.grab().toImage()  # type: ignore[attr-defined]


def has_color(image: QImage, color: str) -> bool:
    """True if a pixel comes close to ``color`` (thin lines are smoothed at the edge)."""
    wanted = QColor(color)

    def close(pixel: QColor) -> bool:
        return (
            abs(pixel.red() - wanted.red())
            + abs(pixel.green() - wanted.green())
            + abs(pixel.blue() - wanted.blue())
        ) < 60

    return any(
        close(image.pixelColor(x, y)) for x in range(image.width()) for y in range(image.height())
    )


def status_part(panel: QueuePanel, row: int) -> QImage:
    rows = panel.list.rows
    rect = rows.row_rect(row)
    return rows.grab(rect.adjusted(rect.width() - 46, 0, 0, 0)).toImage()


@pytest.fixture
def panel(qapp: QApplication) -> QueuePanel:
    panel = QueuePanel()
    panel.show()
    return panel


# --- 1. Work in progress ----------------------------------------------------------


def test_dots_hop_one_after_the_other_once_a_second() -> None:
    assert pytest.approx(1000, abs=200) == BOUNCE_INTERVAL_MS * BOUNCE_STEPS
    lifts = [[dot_lift(phase, dot) for phase in range(BOUNCE_STEPS)] for dot in range(3)]
    peaks = [row.index(max(row)) for row in lifts]
    assert peaks[0] < peaks[1] < peaks[2], "one after the other"
    for row in lifts:
        assert 1.5 < max(row) <= 3.0, "a small hop"
        assert min(row) == 0.0 and row[0] == 0.0
    assert all(row[-1] == 0.0 for row in lifts), "all rest before the next round"
    assert dot_lift(BOUNCE_STEPS + 3, 0) == dot_lift(3, 0)


def test_button_dots_hop_only_while_it_works(qapp: QApplication) -> None:
    button = RoundButton(size=theme.PLAY_BUTTON, icon=Icon.PLAY)
    button.show()
    assert not button.is_animating()

    button.set_icon(Icon.DOTS)
    resting = picture(button)
    assert not button.is_animating(), "resting dots: waiting"

    button.set_icon(Icon.DOTS, animated=True)
    assert button.is_animating() and picture(button) == resting, "a round starts at rest"
    wait_until(lambda: button.phase() >= 3)
    assert picture(button) != resting, "the first dot is in the air"

    button.set_icon(Icon.STOP)
    assert not button.is_animating() and button.phase() == 0
    button.set_icon(Icon.PLAY, animated=True)
    assert not button.is_animating(), "only dots hop"
    button.close()


def test_row_dots_hop_during_the_analysis_and_rest_while_waiting(panel: QueuePanel) -> None:
    rows = panel.list.rows
    waiting = [snapshot(1, "Eins.mp3", JobState.READY), snapshot(2, "Zwei.mp3", JobState.QUEUED)]
    panel.set_jobs(waiting, selected=None)
    assert not rows.is_animating()
    assert [rows.status_text(index) for index in range(2)] == ["wartet", "wartet"]
    resting = status_part(panel, 0)

    working = [replace(waiting[0], state=JobState.ANALYZING), waiting[1]]
    panel.set_jobs(working, selected=1)
    assert rows.status_text(0) == "Analyse", "also when the row is selected"
    panel.set_jobs(working, selected=None)
    assert rows.is_animating()
    assert status_part(panel, 0) == resting, "a round starts at rest"
    wait_until(lambda: rows.phase() >= 3)
    assert status_part(panel, 0) != resting
    still = status_part(panel, 1)
    wait_until(lambda: rows.phase() >= 6)
    assert status_part(panel, 1) == still, "the waiting row keeps still"

    panel.set_jobs(waiting, selected=None)
    assert not rows.is_animating() and status_part(panel, 0) == resting


@pytest.mark.ffmpeg
def test_new_file_shows_its_analysis(window: MainWindow, make_audio: Callable[..., Path]) -> None:
    window.session.set_online_search(False)
    rows = window.queue_panel.list.rows
    (job_id,) = window.add_files([make_audio("Lied.wav", duration=1.0)])
    wait_until(lambda: window.session.job(job_id).info is not None)
    wait_until(lambda: not rows.is_animating())
    assert rows.status_text(0) == "gewählt"


# --- 2. Notices ---------------------------------------------------------------------


def test_finished_row_with_notices_shows_an_accent_mark(panel: QueuePanel) -> None:
    rows = panel.list.rows
    jobs = [
        snapshot(1, "Lied.wav", JobState.DONE, notices=(MONO, LIMIT)),
        snapshot(2, "Glatt.wav", JobState.DONE),
        snapshot(3, "Offen.wav", JobState.READY, notices=(MONO,)),
    ]
    panel.set_jobs(jobs, selected=None)

    assert [rows.status_text(index) for index in range(3)] == ["Hinweis", "fertig", "wartet"]
    assert has_color(status_part(panel, 0), theme.ACCENT)
    assert not has_color(status_part(panel, 1), theme.ACCENT)
    assert rows.tooltip_text(0) == f"Lied.wav\n{MONO}\n{LIMIT}", "word for word"
    assert rows.tooltip_text(1) == "Glatt.wav"

    # The mark stays when the row is selected.
    panel.set_jobs(jobs, selected=1)
    assert rows.status_text(0) == "Hinweis" and has_color(status_part(panel, 0), theme.ACCENT)
    panel.set_jobs(jobs, selected=2)
    assert [rows.status_text(index) for index in range(3)] == ["Hinweis", "gewählt", "wartet"]


def test_menu_tells_the_notices_word_for_word(panel: QueuePanel) -> None:
    panel.set_jobs([snapshot(1, "Lied.wav", JobState.DONE, notices=(MONO, LIMIT))], selected=None)

    menu = panel.context_menu(1)

    assert menu is not None
    first, second, separator, remove, remove_done, clear = menu.actions()
    for action, notice in ((first, MONO), (second, LIMIT)):
        assert isinstance(action, QWidgetAction)
        label = action.defaultWidget()
        assert isinstance(label, QLabel)
        assert label.text() == notice and label.property("tone") == "accent"
        assert label.wordWrap() and label.width() == theme.MENU_TEXT_WIDTH
    assert separator.isSeparator()
    assert [remove.text(), remove_done.text(), clear.text()] == [
        "Aus Warteschlange entfernen", "Fertige entfernen", "Warteschlange leeren",
    ]  # fmt: skip


@pytest.mark.ffmpeg
def test_notice_of_a_real_conversion_reaches_the_row(
    window: MainWindow, make_audio: Callable[..., Path]
) -> None:
    window.session.set_online_search(False)
    (job_id,) = window.add_files([make_audio("Lied.wav", duration=1.0, channels=1)])
    wait_until(lambda: window.session.job(job_id).info is not None)
    wait_until(lambda: window.main_button.text() == "1 Datei konvertieren")
    window.export_tab.vocals_switch.click()
    window.main_button.click()
    wait_until(lambda: window.session.job(job_id).state is JobState.DONE)
    rows = window.queue_panel.list.rows
    wait_until(lambda: rows.status_text(0) == "Hinweis")

    (notice,) = window.session.job(job_id).notices
    assert "Mono" in notice
    assert rows.tooltip_text(0) == f"Lied.wav\n{notice}"
    wait_until(lambda: window.queue_panel.heading.status.text() == "FERTIG")
    assert window.queue_panel.heading.status.dotColor() == theme.OK, "still simply done"

    position = rows.row_rect(0).center()
    QApplication.sendEvent(
        rows,
        QContextMenuEvent(QContextMenuEvent.Reason.Mouse, position, rows.mapToGlobal(position)),
    )
    menu = window.queue_panel.menu
    assert menu is not None
    label = menu.actions()[0].defaultWidget()  # type: ignore[attr-defined]
    assert label.text() == notice
    menu.close()


# --- 3. Tooltip ---------------------------------------------------------------------


def test_shortened_name_is_whole_in_the_tooltip(
    panel: QueuePanel, monkeypatch: pytest.MonkeyPatch
) -> None:
    long_name = "Ein sehr langer Dateiname, der in der schmalen Spalte nie Platz hat – Live.flac"
    clip = snapshot(
        2, long_name, JobState.READY, parent=1, settings=ExportSettings(AudioFormat.MP3, start=10)
    )
    panel.set_jobs([snapshot(1, long_name, JobState.READY), clip], selected=None)
    rows = panel.list.rows
    assert widgets.text_width(theme.Text.ROW, long_name) > rows.width(), "it is shortened"
    shown: list[str] = []
    monkeypatch.setattr(QToolTip, "showText", lambda position, text, *rest: shown.append(text))

    for index in range(2):
        spot = rows.row_rect(index).center()
        QApplication.sendEvent(rows, QHelpEvent(QEvent.Type.ToolTip, spot, rows.mapToGlobal(spot)))

    assert shown == [long_name, f"{long_name} · Ausschnitt 00:10"]
    assert rows.tooltip_text(0) == long_name
