import pytest

from tonspur.core.timecode import format_time, parse_time


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("41", 41.0),
        ("41.5", 41.5),
        ("41,5", 41.5),
        ("0:41", 41.0),
        ("3:52", 232.0),
        ("90", 90.0),
        ("1:02:03,25", 3723.25),
        (" 0:05 ", 5.0),
    ],
)
def test_parse_time(text: str, seconds: float) -> None:
    assert parse_time(text) == pytest.approx(seconds)


@pytest.mark.parametrize("text", ["", "abc", "-1", "1:60", "1:60:00", "1::2", "1:2:3:4", "inf"])
def test_parse_time_rejects(text: str) -> None:
    with pytest.raises(ValueError, match="ungültige Zeitangabe"):
        parse_time(text)


@pytest.mark.parametrize(
    ("seconds", "text"), [(0, "00:00"), (41.9, "00:41"), (232, "03:52"), (3723.25, "1:02:03")]
)
def test_format_time(seconds: float, text: str) -> None:
    assert format_time(seconds) == text
