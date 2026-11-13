"""Thin command line interface on top of tonspur.core."""

import argparse
import contextlib
import io
import logging
import sys
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path

from tonspur.core.convert import TEMPO_MAX, TEMPO_MIN, semitones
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
from tonspur.core.lookup import ACOUSTID_KEY_ENV, AUTO_APPLY_SCORE, MatchSource, default_service
from tonspur.core.metadata import YEAR_PATTERN, Tags
from tonspur.core.normalize import TARGET_LUFS, TARGET_TRUE_PEAK
from tonspur.core.timecode import parse_time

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

    edit = convert_parser.add_argument_group(
        "Bearbeitung",
        "Reihenfolge: Trimmen, Tempo, Gesangsentfernung, Normalisierung. "
        "Gilt für alle angegebenen Dateien.",
    )
    edit.add_argument(
        "--start",
        type=_time,
        metavar="ZEIT",
        help="Startzeit, z. B. 41, 0:41 oder 1:02:03,5",
    )
    edit.add_argument("--end", type=_time, metavar="ZEIT", help="Endzeit (Format wie --start)")
    edit.add_argument(
        "--clip",
        action="store_true",
        help="als Ausschnitt benennen, mit den Schnittzeiten im Dateinamen: "
        '"Lied – Ausschnitt 00.10–00.31.mp3" (braucht --start oder --end)',
    )
    edit.add_argument(
        "--tempo",
        type=_tempo,
        default=1.0,
        metavar="FAKTOR",
        help=f"Tape-Effekt von {TEMPO_MIN:.2f} bis {TEMPO_MAX:.2f}: Tempo und Tonhöhe "
        "ändern sich gemeinsam (Standard: 1.00)",
    )
    edit.add_argument(
        "--remove-vocals",
        action="store_true",
        help="Gesang entfernen (Mitte auslöschen, nur Stereo)",
    )
    edit.add_argument(
        "--normalize",
        action="store_true",
        help=f"Lautstärke normalisieren auf {TARGET_LUFS:g} LUFS, "
        f"True Peak {TARGET_TRUE_PEAK:g} dBTP (EBU R128, zwei Durchgänge)",
    )

    tags = convert_parser.add_argument_group(
        "Metadaten & Cover",
        "Tags und Cover der Quelle werden übernommen, auch aus Videos. Angegebene Werte "
        'ersetzen einzelne Felder, ein leerer Wert ("") löscht das Feld. '
        "Gilt für alle angegebenen Dateien.",
    )
    tags.add_argument("--artist", metavar="TEXT", help="Interpret")
    tags.add_argument("--title", metavar="TEXT", help="Titel")
    tags.add_argument("--album", metavar="TEXT", help="Album")
    tags.add_argument("--year", type=_year, metavar="JAHR", help="Jahr, vierstellig")
    cover = tags.add_mutually_exclusive_group()
    cover.add_argument(
        "--cover",
        type=Path,
        metavar="BILD",
        help="eigenes Cover (JPEG oder PNG) statt des Covers der Quelle; WAV speichert kein Cover",
    )
    cover.add_argument("--no-cover", action="store_true", help="kein Cover übernehmen")
    tags.add_argument(
        "--lookup",
        action="store_true",
        help="Metadaten und Cover online suchen (MusicBrainz) und den besten Treffer "
        f"übernehmen, wenn sein Trefferwert mindestens {AUTO_APPLY_SCORE} beträgt; "
        "--artist, --title, --album, --year und --cover haben Vorrang",
    )

    lookup_parser = commands.add_parser(
        "lookup",
        help="Metadaten zu einer Datei online suchen und die Treffer anzeigen",
        description="Sucht bei MusicBrainz nach Interpret und Titel der Datei, ohne Titel-Tag "
        f"nach dem Dateinamen. Ist die Umgebungsvariable {ACOUSTID_KEY_ENV} gesetzt, wird "
        "die Datei zusätzlich über ihren akustischen Fingerabdruck (AcoustID) gesucht. "
        "Die Treffer stehen auf stdout, der beste zuerst: Nummer, Trefferwert (0–100), "
        "Interpret – Titel · Album (Jahr).",
    )
    lookup_parser.add_argument("file", type=Path, metavar="DATEI", help="Audio- oder Videodatei")
    return parser


def _time(text: str) -> float:
    try:
        return parse_time(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _tempo(text: str) -> float:
    try:
        value = float(text.replace(",", "."))
    except ValueError:
        raise argparse.ArgumentTypeError(f"keine Zahl: {text}") from None
    if not TEMPO_MIN <= value <= TEMPO_MAX:
        raise argparse.ArgumentTypeError(
            f"muss zwischen {TEMPO_MIN:.2f} und {TEMPO_MAX:.2f} liegen"
        )
    return value


def _year(text: str) -> str:
    text = text.strip()
    if text and not YEAR_PATTERN.fullmatch(text):
        raise argparse.ArgumentTypeError(f"muss vierstellig sein, z. B. 1987: {text}")
    return text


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

    if args.start is not None and args.end is not None and args.end <= args.start:
        parser.error("--end muss nach --start liegen.")
    if args.clip and args.start is None and args.end is None:
        parser.error("--clip braucht --start oder --end.")

    settings = ExportSettings(
        format=fmt,
        quality=args.quality,
        out_dir=args.out,
        start=args.start,
        end=args.end,
        tempo=args.tempo,
        remove_vocals=args.remove_vocals,
        normalize=args.normalize,
        clip=args.clip,
        tags=Tags(artist=args.artist, title=args.title, album=args.album, year=args.year),
        cover_image=args.cover,
        source_cover=not args.no_cover,
        lookup=args.lookup,
    )
    if settings.tempo != 1.0:
        print(
            f"Tempo {settings.tempo:.2f}×, Tonhöhe {semitones(settings.tempo):+.1f} Halbtöne",
            file=sys.stderr,
        )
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

    converted = [job for job in jobs if job.state is JobState.DONE]
    failed = [job for job in jobs if job.state is not JobState.DONE]
    for job in converted:
        print(job.output)

    if not failed and len(converted) == len(jobs):
        print(f"Fertig: {_files(len(converted))} konvertiert.", file=sys.stderr)
    else:
        summary = f"Fertig: {len(converted)} von {_files(len(jobs))} konvertiert"
        if failed:
            summary += f", {len(failed)} Fehler"
        print(summary + ".", file=sys.stderr)
    for job in failed:
        print(f"  Fehler: {job.source.name} – {job.error or 'nicht konvertiert'}", file=sys.stderr)
    for job in jobs:
        for notice in job.notices:
            print(f"  Hinweis: {notice}", file=sys.stderr)
    return EXIT_ERROR if failed else EXIT_OK


def _run_lookup(args: argparse.Namespace) -> int:
    path: Path = args.file
    matches = default_service().search(path)
    if not matches:
        print(f"Keine Treffer für {path.name}.", file=sys.stderr)
        return EXIT_OK
    for number, match in enumerate(matches, start=1):
        line = (
            f"{number:>2}  {match.score:>3}  {match.artist or '?'} – {match.title or '?'}"
            f" · {match.album or '?'} ({match.year or '?'})"
        )
        if match.source is MatchSource.FINGERPRINT:
            line += " [Fingerabdruck]"
        print(line)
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
        if args.command == "lookup":
            return _run_lookup(args)
    except TonspurError as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        print("\nAbgebrochen.", file=sys.stderr)
        return EXIT_INTERRUPTED
    raise AssertionError(f"unknown command {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
