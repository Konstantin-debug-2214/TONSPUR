"""Thin command line interface on top of tonspur.core."""

import argparse
import contextlib
import io
import logging
import sys
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path

from tonspur.core.convert import convert
from tonspur.core.errors import TonspurError
from tonspur.core.ffmpeg import Progress
from tonspur.core.formats import DEFAULT_QUALITY, FORMATS, QUALITY_LEVELS, AudioFormat

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_INTERRUPTED = 130


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tonspur",
        description="Audio aus Videos extrahieren und zwischen Audioformaten konvertieren.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {version('tonspur')}",
        help="Versionsnummer anzeigen und beenden",
    )
    commands = parser.add_subparsers(dest="command", metavar="BEFEHL")

    lossy = ", ".join(spec.label for spec in FORMATS.values() if not spec.lossless)
    convert_parser = commands.add_parser(
        "convert",
        help="Datei konvertieren oder Audio aus einem Video extrahieren",
        description="Konvertiert eine Audio- oder Videodatei in ein Audioformat. "
        'Existiert die Zieldatei schon, wird " (1)", " (2)" usw. angehängt.',
    )
    convert_parser.add_argument("source", type=Path, metavar="DATEI", help="Quelldatei")
    convert_parser.add_argument(
        "--format",
        "-f",
        required=True,
        type=str.lower,
        choices=[fmt.value for fmt in AudioFormat],
        help="Zielformat",
    )
    convert_parser.add_argument(
        "--quality",
        "-q",
        type=int,
        choices=QUALITY_LEVELS,
        help=f"Qualität in kbit/s für {lossy} (Standard: {DEFAULT_QUALITY})",
    )
    convert_parser.add_argument(
        "--out",
        "-o",
        type=Path,
        metavar="ORDNER",
        help="Zielordner (Standard: Ordner der Quelldatei)",
    )
    return parser


def _print_progress(progress: Progress) -> None:
    if progress.fraction is None:
        return
    end = "\n" if progress.done else ""
    print(f"\r{progress.fraction * 100:5.1f} %", end=end, file=sys.stderr, flush=True)


def _run_convert(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    fmt = AudioFormat(args.format)
    spec = FORMATS[fmt]
    if spec.lossless and args.quality is not None:
        parser.error(f"--quality entfällt bei {spec.label}, das Format ist verlustfrei.")

    show_progress = sys.stderr.isatty()
    result = convert(
        args.source,
        fmt,
        quality=args.quality,
        out_dir=args.out,
        on_progress=_print_progress if show_progress else None,
    )
    print(result)
    return EXIT_OK


def _use_utf8_output() -> None:
    """Write UTF-8 even when stdout is a pipe.

    On Windows, piped output otherwise uses the ANSI code page (cp1252): umlauts
    arrive garbled and other characters in file names raise UnicodeEncodeError.
    Callers such as ProjectForge read the output as UTF-8.
    """
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            with contextlib.suppress(ValueError, io.UnsupportedOperation):
                stream.reconfigure(encoding="utf-8", errors="backslashreplace")


def main(argv: Sequence[str] | None = None) -> int:
    _use_utf8_output()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command is None:
        parser.print_help()
        return EXIT_OK

    try:
        if args.command == "convert":
            return _run_convert(args, parser)
    except TonspurError as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        print("\nAbgebrochen.", file=sys.stderr)
        return EXIT_INTERRUPTED
    raise AssertionError(f"unknown command {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
