from datetime import datetime
from unittest.mock import MagicMock

from starlette.requests import Request

from novelcast.api.routes.pages.story import story as story_page
from novelcast.core.template_context import TemplateContext


def test_story_page_shows_downloaded_chapters_when_none_match_filter():
    chapter = {
        "id": 13,
        "story_id": 7,
        "chapter_number": 1,
        "label_number": None,
        "title": "The Story Post",
        "created_at": datetime(2026, 12, 10),
    }
    stories = MagicMock()
    stories.get_story.return_value = {"id": 7, "title": "Patreon Story"}
    stories.get_story_authors.return_value = []
    chapters = MagicMock()
    chapters.list_by_story_filtered.return_value = []
    chapters.list_by_story.return_value = [chapter]
    progress = MagicMock()
    settings = MagicMock()
    stats = MagicMock()

    class Templates:
        @staticmethod
        def TemplateResponse(_template, context):
            return context

    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/story",
            "query_string": b"",
            "headers": [],
            "scheme": "http",
            "server": ("testserver", 80),
            "client": ("testclient", 123),
            "root_path": "",
        }
    )

    context = story_page(
        request=request,
        story_id=7,
        stories=stories,
        chapters=chapters,
        progress=progress,
        settings=settings,
        stats=stats,
        current_user=None,
        templates=Templates(),
    )

    assert context[TemplateContext.CHAPTERS] == [chapter]
    chapters.list_by_story_filtered.assert_called_once_with(7)
    chapters.list_by_story.assert_called_once_with(7)
