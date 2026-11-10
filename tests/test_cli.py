import subprocess
import sys
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path

import pytest

from tonspur import cli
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
    assert "Fehler: Datei nicht gefunden" in captured.err


@pytest.mark.parametrize(
    "args",
    [
        ["convert", "x.wav"],  # --format missing
        ["convert", "x.wav", "--format", "aiff"],
        ["convert", "x.wav", "--format", "mp3", "--quality", "256"],
        ["convert", "x.wav", "--format", "wav", "--quality", "320"],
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
