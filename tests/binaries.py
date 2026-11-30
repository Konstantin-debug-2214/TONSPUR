"""Whether the tests must find ffmpeg, ffprobe and fpcalc instead of skipping.

Set TONSPUR_REQUIRE_BINARIES=1 (GitHub Actions does): a missing binary then fails the
run, so a green run really ran the tests that need them.
"""

import os

REQUIRE_BINARIES_ENV = "TONSPUR_REQUIRE_BINARIES"


def binaries_required() -> bool:
    return os.environ.get(REQUIRE_BINARIES_ENV) == "1"
