from novelcast.utils.chapter_order import (
    chapter_order_number,
    get_adjacent_chapter_ids,
    unique_chapters,
)


def test_title_number_is_used_when_storage_number_is_wrong():
    chapter = {"id": 5013, "chapter_number": 196, "title": "The Path of Ascension Chapter 534"}

    assert chapter_order_number(chapter) == 534


def test_duplicate_titles_are_removed_and_sequence_is_sorted():
    chapters = [
        {"id": 2534, "chapter_number": 198, "title": "The Path of Ascension Chapter 198"},
        {"id": 4856, "chapter_number": 27, "title": "The Path of Ascension Chapter 198"},
        {"id": 2535, "chapter_number": 213, "title": "The Path of Ascension Chapter 213"},
    ]

    ordered = unique_chapters(chapters)

    assert [chapter["chapter_number"] for chapter in ordered] == [198, 213]


def test_chapter_534_neighbor_does_not_jump_to_chapter_532():
    chapters = [
        {"id": 5011, "chapter_number": 194, "title": "The Path of Ascension Chapter 532"},
        {"id": 5012, "chapter_number": 195, "title": "The Path of Ascension Chapter 533"},
        {"id": 5013, "chapter_number": 196, "title": "The Path of Ascension Chapter 534"},
    ]

    prev_id, next_id, upcoming = get_adjacent_chapter_ids(chapters, 5013, "asc")

    assert prev_id == 5012
    assert next_id is None
    assert upcoming == []


def test_descending_sort_places_533_after_534():
    chapters = [
        {"id": 5011, "chapter_number": 194, "title": "The Path of Ascension Chapter 532"},
        {"id": 5012, "chapter_number": 195, "title": "The Path of Ascension Chapter 533"},
        {"id": 5013, "chapter_number": 196, "title": "The Path of Ascension Chapter 534"},
    ]

    prev_id, next_id, upcoming = get_adjacent_chapter_ids(chapters, 5013, "desc")

    assert prev_id is None
    assert next_id == 5012
    assert upcoming == [5012, 5011]


def test_book_chapter_titles_keep_their_unique_source_order():
    chapters = [
        {"id": 1, "chapter_number": 1, "title": "Book One: Chapter 1"},
        {"id": 2, "chapter_number": 2, "title": "Book One: Chapter 2"},
        {"id": 3, "chapter_number": 3, "title": "Book Two: Chapter 1"},
    ]

    prev_id, next_id, _ = get_adjacent_chapter_ids(chapters, 2)

    assert prev_id == 1
    assert next_id == 3


def test_decimal_chapter_labels_keep_their_own_sequence():
    chapters = [
        {"id": 1, "chapter_number": 10, "title": "Chapter 2"},
        {"id": 2, "chapter_number": 11, "title": "Chapter 2.1"},
        {"id": 3, "chapter_number": 12, "title": "Chapter 2.10"},
    ]

    assert [chapter["chapter_number"] for chapter in unique_chapters(chapters)] == [10, 11, 12]
