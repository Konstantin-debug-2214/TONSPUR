"""Thin command line interface on top of tonspur.core."""

import argparse
from collections.abc import Sequence
from importlib.metadata import version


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
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    parser.parse_args(argv)
    # No subcommands yet: show the help text.
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
