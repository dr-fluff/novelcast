from novelcast.utils.chapter_order import chapter_order_number


def test_reaching_chapter_12_includes_previous_chapters():
    chapters = [
        {"id": number, "chapter_number": number, "title": f"Chapter {number}"}
        for number in range(1, 14)
    ]

    reached_number = chapter_order_number(chapters[11])
    reached_ids = {
        chapter["id"]
        for chapter in chapters
        if chapter_order_number(chapter) <= reached_number
    }

    assert reached_ids == set(range(1, 13))
    assert 13 not in reached_ids
