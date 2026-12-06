import os
import subprocess
import sys
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path

import pytest

from i18n_catalog import untranslated
from tonspur import cli
from tonspur.core import i18n
from tonspur.core.jobs import JobQueue
from tonspur.core.probe import probe


def test_version_flag_prints_package_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["--version"])

    assert exc_info.value.code == 0
    assert capsys.readouterr().out.strip() == f"tonspur {version('tonspur')}"


def test_without_arguments_shows_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main([]) == 0
    assert "usage: tonspur" in capsys.readouterr().out


def test_cli_and_core_do_not_load_qt() -> None:
    # Fresh interpreter, so modules imported by other tests do not interfere.
    code = (
        "import importlib, pkgutil, sys, tonspur.cli, tonspur.core\n"
        "for m in pkgutil.iter_modules(tonspur.core.__path__, 'tonspur.core.'):\n"
        "    importlib.import_module(m.name)\n"
        "sys.exit('PySide6' in sys.modules)"
    )
    result = subprocess.run([sys.executable, "-c", code], check=False)
    assert result.returncode == 0


# --- convert -----------------------------------------------------------------


@pytest.mark.ffmpeg
def test_convert_prints_result_path(
    make_audio: Callable[..., Path], capsys: pytest.CaptureFixture[str]
) -> None:
    source = make_audio("Lied Ä.wav")

    assert cli.main(["convert", str(source), "--format", "mp3", "--quality", "128"]) == 0

    result = Path(capsys.readouterr().out.strip())
    assert result == source.with_suffix(".mp3")
    info = probe(result)
    assert info.audio is not None and info.audio.bit_rate == 128_000


@pytest.mark.ffmpeg
def test_convert_with_out_dir_and_uppercase_format(
    make_audio: Callable[..., Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = make_audio("Lied.wav")
    out_dir = tmp_path / "Export Ö"

    assert cli.main(["convert", str(source), "-f", "FLAC", "--out", str(out_dir)]) == 0

    assert Path(capsys.readouterr().out.strip()) == out_dir / "Lied.flac"


def test_convert_missing_file_reports_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "fehlt.wav"

    assert cli.main(["convert", str(missing), "--format", "mp3"]) == cli.EXIT_ERROR

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "0 von 1 Datei konvertiert, 1 Fehler" in captured.err
    assert "fehlt.wav – Datei nicht gefunden" in captured.err


def test_convert_folder_without_media(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "notiz.txt").touch()

    assert cli.main(["convert", str(tmp_path), "-f", "mp3"]) == cli.EXIT_ERROR

    assert "Keine Mediendateien gefunden" in capsys.readouterr().err


@pytest.mark.ffmpeg
def test_convert_files_and_folder_in_parallel(
    make_audio: Callable[..., Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    single = make_audio("Einzeln.wav")
    folder = tmp_path / "Album Ä"
    folder.mkdir()
    for name in ["02 Zwei.wav", "01 Eins.mp3"]:
        make_audio(name).rename(folder / name)
    (folder / "Cover.txt").touch()
    (folder / "Bonus").mkdir()
    make_audio("Bonus.wav").rename(folder / "Bonus" / "Bonus.wav")
    out_dir = tmp_path / "Export"

    args = ["convert", str(single), str(folder), "-f", "ogg", "--jobs", "2", "-o", str(out_dir)]
    assert cli.main(args) == cli.EXIT_OK

    captured = capsys.readouterr()
    outputs = [Path(line) for line in captured.out.splitlines()]
    assert outputs == [out_dir / "Einzeln.ogg", out_dir / "01 Eins.ogg", out_dir / "02 Zwei.ogg"]
    assert all(path.is_file() for path in outputs)
    assert "Fertig: 3 Dateien konvertiert." in captured.err


@pytest.mark.ffmpeg
def test_convert_reports_broken_file_and_keeps_others(
    make_audio: Callable[..., Path], capsys: pytest.CaptureFixture[str]
) -> None:
    good = make_audio("Gut.wav")
    broken = good.with_name("Kaputt.mp3")
    broken.write_text("kein Audio", encoding="utf-8")

    assert cli.main(["convert", str(broken), str(good), "-f", "mp3"]) == cli.EXIT_ERROR

    captured = capsys.readouterr()
    assert captured.out.splitlines() == [str(good.with_suffix(".mp3"))]
    assert "1 von 2 Dateien konvertiert, 1 Fehler" in captured.err
    assert "Kaputt.mp3 – " in captured.err


@pytest.mark.parametrize(
    "args",
    [
        ["convert", "x.wav"],  # --format missing
        ["convert", "x.wav", "--format", "aiff"],
        ["convert", "x.wav", "--format", "mp3", "--quality", "256"],
        ["convert", "x.wav", "--format", "wav", "--quality", "320"],
        ["convert", "x.wav", "--format", "mp3", "--jobs", "0"],
        ["convert", "--format", "mp3"],  # no file
    ],
)
def test_convert_rejects_invalid_arguments(
    args: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc_info:
        cli.main(args)

    assert exc_info.value.code == 2
    assert "usage:" in capsys.readouterr().err


def test_quality_on_lossless_format_explains_why(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["convert", "x.wav", "--format", "flac", "--quality", "320"])

    assert "verlustfrei" in capsys.readouterr().err


@pytest.mark.ffmpeg
def test_piped_output_is_utf8(make_audio: Callable[..., Path]) -> None:
    # Characters outside cp1252 must survive when another program reads the output.
    source = make_audio("Lied ✓ 東京.wav")

    result = subprocess.run(
        [sys.executable, "-m", "tonspur.cli", "convert", str(source), "-f", "ogg"],
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    output = Path(result.stdout.decode("utf-8").strip())
    assert output == source.with_suffix(".ogg")
    assert output.is_file()


@pytest.mark.ffmpeg
def test_ctrl_c_cancels_and_cleans_up(
    make_audio: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sources = [make_audio(f"Lang {i}.wav", duration=120.0) for i in range(2)]
    original_start = JobQueue.start

    def start_then_interrupt(self: JobQueue) -> int:
        original_start(self)
        raise KeyboardInterrupt

    monkeypatch.setattr(JobQueue, "start", start_then_interrupt)

    args = ["convert", *map(str, sources), "-f", "flac"]
    assert cli.main(args) == cli.EXIT_INTERRUPTED

    assert "Abgebrochen" in capsys.readouterr().err
    assert sorted(sources[0].parent.iterdir()) == sorted(sources)


# --- Edit options (Phase 3) --------------------------------------------------


@pytest.mark.ffmpeg
def test_convert_with_all_edit_options(
    make_audio: Callable[..., Path], capsys: pytest.CaptureFixture[str]
) -> None:
    source = make_audio("Bearbeitet.wav", duration=6.0)
    args = [
        "convert", str(source), "-f", "wav",
        "--start", "0:01", "--end", "5", "--tempo", "2,0", "--remove-vocals", "--normalize",
    ]  # fmt: skip

    assert cli.main(args) == cli.EXIT_OK

    captured = capsys.readouterr()
    output = Path(captured.out.strip())
    assert probe(output).duration == pytest.approx(2.0, abs=0.05)
    assert "Tempo 2.00×, Tonhöhe +12.0 Halbtöne" in captured.err
    # The source is centre-only, so vocal removal leaves silence: a notice, no error.
    assert "Hinweis:" in captured.err and "zu leise" in captured.err


@pytest.mark.ffmpeg
def test_remove_vocals_on_mono_is_a_notice(
    make_audio: Callable[..., Path], capsys: pytest.CaptureFixture[str]
) -> None:
    mono = make_audio("Mono.wav", channels=1)

    assert cli.main(["convert", str(mono), "-f", "mp3", "--remove-vocals"]) == cli.EXIT_OK

    captured = capsys.readouterr()
    output = Path(captured.out.strip())
    assert output.name == "Mono.mp3" and output.is_file()
    assert "Fertig: 1 Datei konvertiert." in captured.err
    assert (
        "Hinweis: Mono: Gesang entfernen nicht möglich, Mono.wav ohne Effekt konvertiert."
        in captured.err
    )


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        (["--tempo", "3"], "zwischen 0.50 und 2.00"),
        (["--tempo", "schnell"], "keine Zahl"),
        (["--start", "abc"], "ungültige Zeitangabe"),
        (["--start", "0:10", "--end", "0:05"], "--end muss nach --start"),
    ],
)
def test_invalid_edit_options(
    extra: list[str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["convert", "x.wav", "-f", "mp3", *extra])

    assert exc_info.value.code == 2
    assert message in capsys.readouterr().err


# --- Languages ---------------------------------------------------------------


@pytest.fixture
def english(monkeypatch: pytest.MonkeyPatch) -> None:
    """The command line in English, as on a Windows that is not German."""
    monkeypatch.setenv(i18n.LANG_ENV, "en")


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("de", ["Audio aus Videos extrahieren", "BEFEHL", "Datei konvertieren"]),
        ("en", ["Extract audio from videos", "COMMAND", "convert files or extract"]),
    ],
)
def test_help_follows_the_language(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    language: str,
    expected: list[str],
) -> None:
    monkeypatch.setenv(i18n.LANG_ENV, language)

    assert cli.main([]) == 0

    out = capsys.readouterr().out
    assert all(text in out for text in expected), out
    if language == "en":
        assert untranslated(out.splitlines()) == []


@pytest.mark.usefixtures("english")
def test_help_of_both_commands_in_english(capsys: pytest.CaptureFixture[str]) -> None:
    for command in ("convert", "lookup"):
        with pytest.raises(SystemExit) as exc_info:
            cli.main([command, "--help"])
        assert exc_info.value.code == 0

    out = capsys.readouterr().out
    assert "target format" in out
    assert "editing:" in out
    assert '"Song – Clip 00.10–00.31.mp3"' in out
    assert "Searches MusicBrainz for the artist and title of the file" in out
    assert untranslated(out.splitlines()) == []


@pytest.mark.usefixtures("english")
def test_errors_in_english(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing = tmp_path / "missing.wav"

    assert cli.main(["convert", str(missing), "--format", "mp3"]) == cli.EXIT_ERROR
    err = capsys.readouterr().err
    assert "Done: 0 of 1 file converted, 1 error." in err
    assert f"Error: missing.wav – File not found: {missing}" in err

    with pytest.raises(SystemExit):
        cli.main(["convert", str(missing), "-f", "flac", "-q", "320"])
    assert "--quality does not apply to FLAC, the format is lossless." in capsys.readouterr().err

    with pytest.raises(SystemExit):
        cli.main(["convert", str(missing), "-f", "mp3", "--tempo", "3"])
    assert "must be between 0.50 and 2.00" in capsys.readouterr().err


@pytest.mark.ffmpeg
@pytest.mark.parametrize(
    ("language", "name", "summary"),
    [
        ("de", "Track – Ausschnitt 00.00–00.01.mp3", "Fertig: 2 Dateien konvertiert."),
        ("en", "Track – Clip 00.00–00.01.mp3", "Done: 2 files converted."),
    ],
)
def test_clip_names_and_summary_follow_the_language(
    make_audio: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    language: str,
    name: str,
    summary: str,
) -> None:
    monkeypatch.setenv(i18n.LANG_ENV, language)
    first, second = make_audio("Track.wav", channels=1), make_audio("Second.wav")

    args = ["convert", str(first), str(second), "-f", "mp3", "--end", "1.5", "--clip"]
    assert cli.main([*args, "--remove-vocals"]) == 0

    captured = capsys.readouterr()
    assert Path(captured.out.splitlines()[0]).name == name
    assert summary in captured.err
    if language == "en":
        assert "Note: Mono: vocals cannot be removed, Track.wav converted" in captured.err
        assert untranslated(captured.err.splitlines()) == []


def test_language_of_a_real_process_comes_from_the_environment() -> None:
    env = {**os.environ, i18n.LANG_ENV: "en"}
    command = [sys.executable, "-m", "tonspur.cli", "convert", "--help"]

    result = subprocess.run(command, capture_output=True, env=env, check=False)

    assert result.returncode == 0
    assert "target format" in result.stdout.decode("utf-8")
