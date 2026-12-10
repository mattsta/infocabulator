import pytest

from infocabulator.domain.durations import parse_iso8601_duration, parse_offset, start_offset


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("PT3M33S", 213),
        ("PT1H2M3S", 3723),
        ("P1DT1S", 86401),
        ("PT45S", 45),
        ("P0D", None),
        ("", None),
        (None, None),
        ("garbage", None),
    ],
)
def test_iso8601(value, expected):
    assert parse_iso8601_duration(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [("90", 90), ("90s", 90), ("1m30s", 90), ("1h2m3s", 3723), ("", None), ("abc", None)],
)
def test_offset(value, expected):
    assert parse_offset(value) == expected


def test_start_offset_from_urls():
    assert start_offset("https://youtu.be/x?t=1m5s") == 65
    assert start_offset("https://www.youtube.com/watch?v=x&start=30") == 30
    assert start_offset("https://www.youtube.com/watch?v=x#t=12") == 12
    assert start_offset("https://www.youtube.com/watch?v=x") is None
