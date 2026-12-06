
from pathlib import Path

from novelcast.pipeline.story_pipeline import StoryPipeline


class FakeFileUtils:
    def safe(self, value):
        return value.replace("/", "_")

    def write_chapter(self, base_dir, filename, content):
        path = Path(base_dir) / filename
        path.write_text(content, encoding="utf-8")
        return path


class FakeChaptersRepository:
    def __init__(self):
        self.upserts = []

    def upsert(self, *args):
        self.upserts.append(args)


def test_persist_chapter_preserves_source_url(tmp_path):
    chapters_repo = FakeChaptersRepository()
    pipeline = StoryPipeline(
        stories_repo=None,
        chapters_repo=chapters_repo,
        file_utils=FakeFileUtils(),
    )

    source_url = (
        "https://www.royalroad.com/fiction/40920/"
        "the-path-of-ascension/chapter/3796761/"
        "the-path-of-ascension-chapter-509"
    )
    chapter = {
        "number": 1,
        "title": "Chapter 509",
        "url": source_url,
        "content": "<p>Test chapter</p>",
    }

    pipeline._persist_chapter(
        story_id=1,
        base_dir=tmp_path,
        story={
            "source_url": "https://www.royalroad.com/fiction/40920/the-path-of-ascension",
        },
        ch=chapter,
    )

    assert len(chapters_repo.upserts) == 1
    saved_url = chapters_repo.upserts[0][3]
    assert saved_url == source_url
    assert "#chapter-1" not in saved_url


def test_persist_chapter_reuses_filename_when_title_changes(tmp_path):
    chapters_repo = FakeChaptersRepository()
    pipeline = StoryPipeline(
        stories_repo=None,
        chapters_repo=chapters_repo,
        file_utils=FakeFileUtils(),
    )
    story = {"source_url": "https://example.com/story"}
    chapter = {
        "number": 1,
        "title": "Old title",
        "url": "https://example.com/story/chapter/1",
        "content": "Old content",
    }

    pipeline._persist_chapter(1, tmp_path, story, chapter)
    chapter.update(number=2, title="New title", content="Updated content")
    pipeline._persist_chapter(1, tmp_path, story, chapter)

    paths = list(tmp_path.glob("*.html"))
    assert len(paths) == 1
    assert paths[0].read_text(encoding="utf-8") == "Updated content"
    assert chapters_repo.upserts[0][4] == chapters_repo.upserts[1][4]


class FakeStoriesRepository:
    def __init__(self, local_path):
        self.local_path = str(local_path)

    def get_by_id(self, story_id):
        return {"local_path": self.local_path}

    def set_story_setting(self, *args):
        pass
    
    def update_chapter_stats(self, *args):
        pass

    def update_cover(self, story_id, cover_path):
        self.cover_path = cover_path


class FakeAppendChaptersRepository(FakeChaptersRepository):
    def get_chapter_numbers(self, story_id):
        return {1}

    def get_by_story(self, story_id):
        return []
    
    def get_downloaded_numbers(self, story_id):
        return set()
    
    

def test_append_does_not_report_existing_chapter_as_new(tmp_path):
    chapters_repo = FakeAppendChaptersRepository()
    pipeline = StoryPipeline(
        stories_repo=FakeStoriesRepository(tmp_path),
        chapters_repo=chapters_repo,
        file_utils=FakeFileUtils(),
    )

    result = pipeline.append_new_chapters(
        story_id=1,
        story={
            "author": "Test Author",
            "title": "Test Story",
            "source_url": "https://example.com/story",
            "chapters": [
                {
                    "number": 1,
                    "title": "Chapter 1",
                    "url": "https://example.com/story/chapter/1",
                    "content": "<p>Existing chapter</p>",
                },
                {
                    "number": 2,
                    "title": "Chapter 2",
                    "url": "https://example.com/story/chapter/2",
                    "content": "<p>New chapter</p>",
                },
            ],
        },
    )

    assert result == [2]
    assert len(chapters_repo.upserts) == 1
    assert chapters_repo.upserts[0][1] == 2


def test_append_persists_changed_title_at_existing_chapter_number(tmp_path):
    existing_file = tmp_path / "001_Chapter_198.html"
    existing_file.write_text("Old chapter content", encoding="utf-8")

    class ExistingChapterRepository(FakeAppendChaptersRepository):
        def get_by_story(self, story_id):
            return [{
                "chapter_number": 198,
                "title": "Chapter 198",
                "file_path": str(existing_file),
            }]

        def get_chapter_numbers(self, story_id):
            return {198}

        def get_downloaded_numbers(self, story_id):
            return {198}

    chapters_repo = ExistingChapterRepository()
    pipeline = StoryPipeline(
        stories_repo=FakeStoriesRepository(tmp_path),
        chapters_repo=chapters_repo,
        file_utils=FakeFileUtils(),
    )

    result = pipeline.append_new_chapters(
        story_id=1,
        story={
            "author": "Test Author",
            "title": "Test Story",
            "source_url": "https://example.com/story",
            "chapters": [{
                "number": 198,
                "title": "The Path of Ascension Chapter 537",
                "content": "New chapter content",
            }],
        },
    )

    assert result == [198]
    assert len(chapters_repo.upserts) == 1
    assert chapters_repo.upserts[0][2] == "The Path of Ascension Chapter 537"


def test_append_stats_ignore_downloaded_legacy_chapters():
    class StatsStoriesRepository:
        def update_chapter_stats(self, *args):
            self.stats = args

    class StatsChaptersRepository:
        def get_downloaded_numbers(self, story_id):
            return {1, 198, 529}

        def get_chapter_numbers(self, story_id):
            return {1, 198, 529}

    stories_repo = StatsStoriesRepository()
    pipeline = StoryPipeline(
        stories_repo=stories_repo,
        chapters_repo=StatsChaptersRepository(),
        file_utils=FakeFileUtils(),
    )

    pipeline._update_append_stats(1, list(range(1, 199)))

    assert stories_repo.stats[3] == 198


def test_append_stats_do_not_regress_chapter_stats_on_partial_sync():
    class StatsStoriesRepository:
        def update_chapter_stats(self, *args):
            self.stats = args

    class StatsChaptersRepository:
        def get_downloaded_numbers(self, story_id):
            return {950, 951, 952}

        def get_chapter_numbers(self, story_id):
            return {950, 951, 952}

    stories_repo = StatsStoriesRepository()
    pipeline = StoryPipeline(
        stories_repo=stories_repo,
        chapters_repo=StatsChaptersRepository(),
        file_utils=None,
    )

    pipeline._update_append_stats(
        1,
        list(range(1, 26)),
        previous_latest_online=1036,
        previous_online_count=1036,
        previous_latest_downloaded=1036,
    )

    assert stories_repo.stats[0] == 1036
    assert stories_repo.stats[2] == 1036
    assert stories_repo.stats[3] == 1036
    assert stories_repo.stats[4] == 1036


def test_append_refreshes_a_changed_source_cover(tmp_path):
    stories_repo = FakeStoriesRepository(tmp_path)
    chapters_repo = FakeAppendChaptersRepository()
    pipeline = StoryPipeline(
        stories_repo=stories_repo,
        chapters_repo=chapters_repo,
        file_utils=FakeFileUtils(),
    )

    pipeline.append_new_chapters(
        story_id=1,
        story={
            "author": "Test Author",
            "title": "Test Story",
            "cover_image": b"new cover bytes",
            "chapters": [],
        },
    )

    assert (tmp_path / "cover.jpg").read_bytes() == b"new cover bytes"
    assert stories_repo.cover_path == str(tmp_path / "cover.jpg")
