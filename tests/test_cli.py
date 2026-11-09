import subprocess
import sys
from importlib.metadata import version

import pytest

from tonspur import cli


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
    code = "import sys, tonspur.cli, tonspur.core; sys.exit('PySide6' in sys.modules)"
    result = subprocess.run([sys.executable, "-c", code], check=False)
    assert result.returncode == 0
