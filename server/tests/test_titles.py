import pytest

from infocabulator.domain.titles import clean_title, is_meaningful_title

URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("(3) Great Talk - YouTube", "Great Talk"),
        ("(99+) Song - YouTube Music", "Song"),
        ("  Plain title  ", "Plain title"),
        ("", None),
        (None, None),
    ],
)
def test_clean_title(raw, expected):
    assert clean_title(raw) == expected


@pytest.mark.parametrize(
    "title",
    [
        None,
        "",
        "YouTube",
        URL,
        "www.youtube.com/watch?v=dQw4w9WgXcQ",
        "youtube.com",
        "New Tab",
    ],
)
def test_placeholder_titles_are_rejected(title):
    assert not is_meaningful_title(title, URL)


def test_real_title_is_accepted():
    assert is_meaningful_title("Rick Astley - Never Gonna Give You Up", URL)
