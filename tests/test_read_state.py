from novelcast.api.routes.pages.helpers import progress_percent


def test_progress_percent_is_zero_without_continue_chapter():
    chapter_list = [{"id": 1}, {"id": 2}]

    assert progress_percent(chapter_list, set(), {"furthest_chapter_id": None}, None) == 0


def test_progress_percent_is_partial_with_continue_chapter():
    chapter_list = [{"id": 1}, {"id": 2}]

    assert progress_percent(chapter_list, {1}, {"furthest_chapter_id": 1}, 1) == 50
