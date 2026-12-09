from novelcast.services.chapters_service import ChaptersService


class ChapterRepositoryStub:
    def __init__(self, chapters):
        self.chapters = chapters

    def get_downloaded_listing(self, _story_id):
        return [dict(chapter) for chapter in self.chapters]

    def get_downloaded_listing_for_stories(self, _story_ids):
        return [dict(chapter) for chapter in self.chapters]


class ChapterFilterStub:
    def get_enabled_regexes(self):
        return [r"\bchapter\s+(\d+(?:\.\d+)*)"]


def test_story_listing_extracts_existing_db_pattern_label_for_legacy_rows():
    service = ChaptersService(
        ChapterRepositoryStub(
            [{"id": 1, "story_id": 7, "chapter_number": 202, "label_number": None, "title": "Chapter 541"}]
        ),
        ChapterFilterStub(),
    )

    chapters = service.list_by_story_filtered(7)

    assert chapters[0]["label_number"] == "541"


def test_bulk_story_listing_extracts_same_label_for_legacy_rows():
    service = ChaptersService(
        ChapterRepositoryStub(
            [{"id": 1, "story_id": 7, "chapter_number": 202, "label_number": None, "title": "Chapter 541"}]
        ),
        ChapterFilterStub(),
    )

    chapters = service.list_by_stories_filtered([7])

    assert chapters[7][0]["label_number"] == "541"
