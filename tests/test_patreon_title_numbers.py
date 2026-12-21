# novelcast/tests/test_patreon_title_numbers.py
import pytest

from novelcast.parser.patreon_parser import PatreonParser

@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("MBOT #2 Chapter 43 - Sand, Fire, and Fish", 43),
        ("MBOT Chapter 3 - Manly Man", 3),
        ("MBOT-1 Chapter 4 Audio Draft", 4),
        ("MBOT Chapter 30 mb - Suspect", 30),
        ("Chapter #12: One Percent", 12),
        ("MBOT Book 1 Link", 1),
        ("Announcement", 1),
    ],
)
def test_title_number_is_the_number_after_the_word_chapter(title, expected):
    assert PatreonParser()._extract_chapter_number_from_title(title) == expected


def test_parser_sorts_book_two_after_book_one():
    records = [
        {"title": "MBOT Chapter 1 - Status Report", "files": [], "text": "<p>a</p>"},
        {"title": "MBOT #2 Chapter 43 - Sand", "files": [], "text": "<p>b</p>"},
        {"title": "MBOT Chapter 3 - Manly Man", "files": [], "text": "<p>c</p>"},
        {"title": "MBOT Chapter 2 - Aggressive Introduction", "files": [], "text": "<p>d</p>"},
    ]
    parser = PatreonParser()
    parser._post_content_to_html = lambda record, embed_images: record["text"]

    story = parser.parse({"title": "S", "author": "A", "raw": {"post_records": records}})

    assert [chapter["title"] for chapter in story["chapters"]] == [
        "MBOT Chapter 1 - Status Report",
        "MBOT Chapter 2 - Aggressive Introduction",
        "MBOT Chapter 3 - Manly Man",
        "MBOT #2 Chapter 43 - Sand",
    ]
    assert [chapter["number"] for chapter in story["chapters"]] == [1, 2, 3, 4]