from novelcast.utils.chapter_order import (
    chapter_order_number,
    get_adjacent_chapter_ids,
    unique_chapters,
)


def test_sequence_number_is_used_for_order_when_title_has_a_different_label():
    chapter = {"id": 5013, "chapter_number": 196, "title": "The Path of Ascension Chapter 534"}

    assert chapter_order_number(chapter) == 196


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


def test_bracketed_book_labels_do_not_override_global_chapter_numbers():
    chapters = [
        {"id": 1, "chapter_number": 1, "title": "Chapter 1 - The Passage"},
        {"id": 2, "chapter_number": 2, "title": "Chapter 2 - Invasion"},
        {"id": 3, "chapter_number": 2015, "title": "[BOOK 5 START] Chapter 203 - The Cycle Scythe"},
        {"id": 4, "chapter_number": 2016, "title": "Chapter 204 - Perpetual Motion War Machine"},
        {"id": 5, "chapter_number": 2017, "title": "[BOOK 5 FINALE] Chapter 250 - Freddy's Death (part 1)"},
        {"id": 6, "chapter_number": 2018, "title": "[BOOK 5 FINALE] Chapter 250 - Freddy's Death (part 2)"},
    ]

    ordered = unique_chapters(chapters)

    assert [chapter["id"] for chapter in ordered] == [1, 2, 3, 4, 5, 6]


def test_sequence_order_keeps_side_story_restarted_chapters_in_place():
    chapters = [
        {"id": 77, "chapter_number": 77, "label_number": "77", "title": "The Path of Ascension Chapter 77"},
        {"id": 45, "chapter_number": 45, "label_number": "1", "title": "PoA The Concept of Death Chapter 1"},
        {"id": 2, "chapter_number": 2, "label_number": "2", "title": "The Path of Ascension Chapter 2"},
        {"id": 44, "chapter_number": 44, "label_number": "44", "title": "The Path of Ascension Chapter 44"},
        {"id": 1, "chapter_number": 1, "label_number": "1", "title": "The Path of Ascension Chapter 1"},
        {"id": 46, "chapter_number": 46, "label_number": "2", "title": "PoA The Concept of Death Chapter 2"},
    ]

    ordered = unique_chapters(chapters)

    assert [chapter["id"] for chapter in ordered] == [1, 2, 44, 45, 46, 77]
