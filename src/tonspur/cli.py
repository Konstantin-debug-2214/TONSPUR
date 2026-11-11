"""Thin command line interface on top of tonspur.core."""

import argparse
import contextlib
import io
import logging
import sys
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path

from tonspur.core.errors import TonspurError
from tonspur.core.formats import DEFAULT_QUALITY, FORMATS, QUALITY_LEVELS, AudioFormat
from tonspur.core.jobs import (
    ExportSettings,
    JobQueue,
    JobState,
    QueuePhase,
    QueueStatus,
    default_workers,
    expand_sources,
)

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
        description="Konvertiert Audio- und Videodateien in ein Audioformat, mehrere "
        'gleichzeitig. Existiert eine Zieldatei schon, wird " (1)", " (2)" usw. angehängt. '
        "Die Pfade der neuen Dateien stehen auf stdout, eine pro Zeile.",
    )
    convert_parser.add_argument(
        "sources",
        type=Path,
        nargs="+",
        metavar="PFAD",
        help="Dateien oder Ordner (bei Ordnern nur die Mediendateien direkt darin, "
        "ohne Unterordner)",
    )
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
    convert_parser.add_argument(
        "--jobs",
        "-j",
        type=_positive_int,
        metavar="N",
        help=f"Anzahl paralleler Konvertierungen (Standard: {default_workers()})",
    )
    return parser


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"keine ganze Zahl: {text}") from None
    if value < 1:
        raise argparse.ArgumentTypeError("muss mindestens 1 sein")
    return value


class _ProgressLine:
    """Single status line on stderr, only when stderr is a terminal."""

    def __init__(self) -> None:
        self._enabled = sys.stderr.isatty()
        self._width = 0

    def update(self, status: QueueStatus) -> None:
        if not self._enabled:
            return
        if status.phase is QueuePhase.CONVERTING:
            text = f"{status.label} · {status.fraction * 100:3.0f} %"
        elif status.phase is QueuePhase.ANALYZING:
            text = status.label
        else:
            return
        self._write(text)

    def clear(self) -> None:
        if self._enabled and self._width:
            self._write("")
            print("\r", end="", file=sys.stderr, flush=True)
            self._width = 0

    def _write(self, text: str) -> None:
        padding = " " * max(self._width - len(text), 0)
        print(f"\r{text}{padding}", end="", file=sys.stderr, flush=True)
        self._width = len(text)


def _files(count: int) -> str:
    return "1 Datei" if count == 1 else f"{count} Dateien"


def _run_convert(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    fmt = AudioFormat(args.format)
    spec = FORMATS[fmt]
    if spec.lossless and args.quality is not None:
        parser.error(f"--quality entfällt bei {spec.label}, das Format ist verlustfrei.")

    sources = expand_sources(args.sources)
    if not sources:
        print("Fehler: Keine Mediendateien gefunden.", file=sys.stderr)
        return EXIT_ERROR

    settings = ExportSettings(format=fmt, quality=args.quality, out_dir=args.out)
    progress = _ProgressLine()
    with JobQueue(max_workers=args.jobs, on_status=progress.update) as queue:
        try:
            queue.add(sources, settings)
            queue.wait()
            queue.start()
            queue.wait()
        except KeyboardInterrupt:
            queue.cancel_all()
            queue.wait()
            progress.clear()
            print("Abgebrochen, unfertige Dateien wurden gelöscht.", file=sys.stderr)
            return EXIT_INTERRUPTED
        jobs = queue.jobs()
    progress.clear()

    done = [job for job in jobs if job.state is JobState.DONE]
    failed = [job for job in jobs if job.state is not JobState.DONE]
    for job in done:
        print(job.output)

    if not failed:
        print(f"Fertig: {_files(len(done))} konvertiert.", file=sys.stderr)
        return EXIT_OK
    print(
        f"Fertig: {len(done)} von {_files(len(jobs))} konvertiert, {len(failed)} Fehler:",
        file=sys.stderr,
    )
    for job in failed:
        print(f"  {job.source.name} – {job.error or 'nicht konvertiert'}", file=sys.stderr)
    return EXIT_ERROR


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
