"""Clips: a part of a file as a job and a file of its own."""

import time
from collections.abc import Callable
from pathlib import Path

import pytest

from tonspur import cli
from tonspur.core.convert import clip_stem, convert, target_path
from tonspur.core.errors import SettingsError
from tonspur.core.formats import AudioFormat
from tonspur.core.jobs import ExportSettings, JobQueue, JobState
from tonspur.core.metadata import read_tags
from tonspur.core.probe import probe


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (10.0, 31.0, "Lied – Ausschnitt 00.10–00.31"),
        (10.9, 31.99, "Lied – Ausschnitt 00.10–00.31"),
        (None, 75.0, "Lied – Ausschnitt 00.00–01.15"),
        (0.0, 3725.0, "Lied – Ausschnitt 00.00–1.02.05"),
        (41.0, None, "Lied – Ausschnitt 00.41"),
    ],
)
def test_clip_stem(start: float | None, end: float | None, expected: str) -> None:
    assert clip_stem("Lied", start, end) == expected


def test_clip_name_is_a_valid_windows_file_name() -> None:
    name = target_path(
        Path("D:/Musik/Über Uns.mp4"), AudioFormat.MP3, stem=clip_stem("Über Uns", 10, 31)
    ).name
    assert name == "Über Uns – Ausschnitt 00.10–00.31.mp3"
    assert not set(name) & set('<>:"/\\|?*')


@pytest.mark.ffmpeg
def test_convert_names_a_clip_after_its_times(make_audio: Callable[..., Path]) -> None:
    source = make_audio("Lied Ä.wav", duration=4.0, tags={"title": "Lied"})

    first = convert(source, AudioFormat.FLAC, start=1.0, end=3.0, clip=True)
    again = convert(source, AudioFormat.FLAC, start=1.0, end=3.0, clip=True)
    open_end = convert(source, AudioFormat.FLAC, start=2.0, clip=True)
    whole = convert(source, AudioFormat.FLAC, start=1.0, end=3.0)

    assert first.output.name == "Lied Ä – Ausschnitt 00.01–00.03.flac"
    assert again.output.name == "Lied Ä – Ausschnitt 00.01–00.03 (1).flac"
    assert open_end.output.name == "Lied Ä – Ausschnitt 00.02–00.04.flac", "end of the file"
    assert whole.output.name == "Lied Ä.flac", "without clip the name stays"
    assert probe(first.output).duration == pytest.approx(2.0, abs=0.01)
    assert read_tags(first.output).title == "Lied", "tags of the original"


@pytest.mark.ffmpeg
def test_clip_jobs_follow_their_original(make_audio: Callable[..., Path]) -> None:
    first = make_audio("Eins.wav", duration=4.0)
    second = make_audio("Zwei.wav", duration=4.0)
    updates: list[tuple[int, JobState]] = []
    with JobQueue(
        max_workers=2, on_job_update=lambda job: updates.append((job.id, job.state))
    ) as queue:
        one, two = queue.add([first, second], ExportSettings(AudioFormat.FLAC))
        assert queue.wait(timeout=30)

        clip = queue.add_clip(one, ExportSettings(AudioFormat.FLAC, start=1.0, end=3.0, clip=True))
        # The clip of a clip belongs to the same original and comes after its sibling.
        other = queue.add_clip(clip, ExportSettings(AudioFormat.FLAC, start=2.0, clip=True))

        jobs = queue.jobs()
        assert [job.id for job in jobs] == [one, clip, other, two]
        assert [job.parent for job in jobs] == [None, one, one, None]
        cut = queue.job(clip)
        assert cut.state is JobState.READY and cut.source == first
        assert cut.info is queue.job(one).info, "no second analysis"
        assert (clip, JobState.ANALYZING) not in updates and (clip, JobState.READY) in updates

        assert queue.start() == 4
        assert queue.wait(timeout=60)
        outputs = {job.id: job.output for job in queue.jobs()}
        assert all(job.state is JobState.DONE for job in queue.jobs())

    assert outputs[one] == first.with_suffix(".flac")
    assert outputs[clip] == first.with_name("Eins – Ausschnitt 00.01–00.03.flac")
    assert outputs[other] == first.with_name("Eins – Ausschnitt 00.02–00.04.flac")
    assert outputs[clip] is not None
    assert probe(outputs[clip]).duration == pytest.approx(2.0, abs=0.01)


@pytest.mark.ffmpeg
def test_only_an_analysed_file_can_be_cut(
    make_audio: Callable[..., Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = tmp_path / "Kaputt.wav"
    broken.write_bytes(b"kein Ton")
    with JobQueue(max_workers=1) as queue:
        (bad,) = queue.add([broken], ExportSettings(AudioFormat.MP3))
        assert queue.wait(timeout=30)
        with pytest.raises(ValueError, match="analysed"):
            queue.add_clip(bad, ExportSettings(AudioFormat.MP3, start=1.0, clip=True))

        (good,) = queue.add([make_audio(duration=2.0)], ExportSettings(AudioFormat.MP3))
        deadline = time.monotonic() + 30
        while queue.job(good).info is None and time.monotonic() < deadline:
            time.sleep(0.02)
        with pytest.raises(SettingsError):
            queue.add_clip(good, ExportSettings(AudioFormat.MP3, start=3.0, end=1.0, clip=True))
        assert [job.id for job in queue.jobs()] == [bad, good]


@pytest.mark.ffmpeg
def test_cli_clip(make_audio: Callable[..., Path], capsys: pytest.CaptureFixture[str]) -> None:
    source = make_audio("Lied.wav", duration=4.0)

    code = cli.main(
        ["convert", str(source), "-f", "mp3", "--start", "1", "--end", "0:03", "--clip"]
    )

    assert code == 0
    result = Path(capsys.readouterr().out.strip())
    assert result == source.with_name("Lied – Ausschnitt 00.01–00.03.mp3")
    assert probe(result).duration == pytest.approx(2.0, abs=0.06)


def test_cli_clip_needs_a_trim(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["convert", "Lied.wav", "-f", "mp3", "--clip"])
    assert exit_info.value.code == 2
    assert "--clip braucht --start oder --end" in capsys.readouterr().err
