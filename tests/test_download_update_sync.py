import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

from novelcast.services.workers.sync_worker import _run_auto_check
from novelcast.engine.engine_fanficfare import FanFicFareEngine
from novelcast.services.story_download_service import StoryDownloadService
from novelcast.services.story_service import StoryService
from novelcast.services.sync_service import LibrarySyncService


class FakePipeline:
    def __init__(self):
        self.persist_calls = []
        self.append_calls = []
        self.chapters_repo = MagicMock()
        self.local_epub_path = None

    def get_local_epub_path(self, story_id):
        return self.local_epub_path

    def persist(self, story_id, parsed):
        self.persist_calls.append((story_id, parsed))

    def append_new_chapters(self, story_id, parsed):
        self.append_calls.append((story_id, parsed))
        existing = set(self.chapters_repo.get_chapter_numbers(story_id) or [])
        return [ch["number"] for ch in parsed.get("chapters", []) if ch["number"] not in existing]
    
    def integrity_check(self, story_id):
        return {
            "ok": True,
            "missing": [],
            "restored": [],
            "not_in_epub": [],
            "needs_redownload": False,
        }


class TestStoryDownloadService(unittest.TestCase):
    def setUp(self):
        self.orchestrator = MagicMock()
        self.parser = MagicMock()
        self.stories_repo = MagicMock()
        self.pipeline = FakePipeline()
        self.notifier = MagicMock()
        self.settings_service = MagicMock()
        self.service = StoryDownloadService(
            orchestrator=self.orchestrator,
            pipeline=self.pipeline,
            parser=self.parser,
            stories_repo=self.stories_repo,
            settings_service=self.settings_service,
            notifier=self.notifier,
        )
        self.service.telegram = MagicMock()

    def test_add_story_skips_existing_story(self):
        self.stories_repo.get_by_url.return_value = {
            "id": 123,
            "title": "Existing Story",
        }

        story_id = self.service.add_story("https://example.com/story")

        self.assertEqual(story_id, 123)
        self.orchestrator.download.assert_not_called()
        self.notifier.assert_any_call(
            "download_finished",
            {
                "download_id": unittest.mock.ANY,
                "story_id": 123,
                "title": "Existing Story",
            },
        )

    def test_add_story_persists_downloaded_story(self):
        raw = {
            "url": "https://example.com/story",
            "title": "New Story",
            "author": "Jane Doe",
            "file_path": "/tmp/story.epub",
        }
        parsed = {
            "title": "New Story",
            "author": "Jane Doe",
            "chapters": [{"number": 1}, {"number": 2}],
        }

        self.stories_repo.get_by_url.return_value = None
        self.orchestrator.download.return_value = raw
        self.parser.parse.return_value = parsed
        self.stories_repo.create.return_value = 42
        self.stories_repo.get_by_id.return_value = {"id": 42, "local_path": None}
        self.stories_repo.update_full_metadata.return_value = {"id": 42}

        story_id = self.service.add_story("https://example.com/story")

        self.assertEqual(story_id, 42)
        self.parser.parse.assert_called_once_with(raw)
        self.assertEqual(len(self.pipeline.persist_calls), 1)
        self.assertEqual(self.pipeline.persist_calls[0][0], 42)
        self.assertTrue(self.notifier.called)

    def test_update_story_returns_new_chapters(self):
        story = {
            "id": 101,
            "source_url": "https://example.com/story",
            "title": "Story",
            "telegram_notifications": False,
        }
        raw = {
            "url": "https://example.com/story",
            "title": "Story",
            "author": "Jane Doe",
            "file_path": "/tmp/story.epub",
        }
        parsed = {
            "title": "Story",
            "chapters": [{"number": 1}, {"number": 2}],
        }

        self.orchestrator.check_updates.return_value = {"zchapters": [1, 2]}
        self.orchestrator.download.return_value = raw
        self.parser.parse.return_value = parsed
        self.stories_repo.get_by_id.return_value = {"id": 101, "local_path": None}
        self.stories_repo.update_full_metadata.return_value = {"id": 101}
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = [1]
        self.pipeline.local_epub_path = Path("/library/story/story.epub")

        result = self.service.update_story(story)

        self.assertEqual(result["story_id"], 101)
        self.assertEqual(result["new_chapters"], 1)
        self.assertEqual(result["chapter_numbers"], [2])
        self.assertEqual(self.pipeline.persist_calls, [])
        self.assertEqual(len(self.pipeline.append_calls), 1)
        self.service.telegram.notify_story_updated.assert_not_called()
        self.assertEqual(
            self.orchestrator.download.call_args.kwargs["existing_epub"],
            str(self.pipeline.local_epub_path),
        )

    def test_update_story_skips_full_download_when_chapters_match(self):
        story = {"id": 102, "source_url": "https://example.com/story", "title": "Story"}
        self.orchestrator.check_updates.return_value = {"zchapters": [1, 2]}
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = [1, 2]

        result = self.service.update_story(story)

        self.assertEqual(result["new_chapters"], 0)
        self.assertTrue(result["up_to_date"])
        self.orchestrator.download.assert_not_called()
        self.assertEqual(self.pipeline.append_calls, [])

    def test_update_story_skips_download_when_local_has_extra_chapters(self):
        story = {"id": 103, "source_url": "https://example.com/story", "title": "Story"}
        self.orchestrator.check_updates.return_value = {"zchapters": [1, 2]}
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = [1, 2, 3]

        result = self.service.update_story(story)

        self.assertTrue(result["up_to_date"])
        self.assertEqual(result["new_chapters"], 0)
        self.orchestrator.download.assert_not_called()

    def test_check_story_updates_returns_pending_chapters(self):
        story = {"id": 200, "source_url": "https://example.com/story"}
        raw = {"zchapters": [1, 2, 3]}

        self.orchestrator.check_updates.return_value = raw
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = [1, 2]

        result = self.service.check_story_updates(story)

        self.assertEqual(result["pending_chapters"], 1)
        self.assertEqual(result["chapter_numbers"], [3])


class TestFanFicFareEngine(unittest.TestCase):
    def test_update_epub_uses_a_staged_existing_epub(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            download_dir = root / "downloads"
            download_dir.mkdir()
            existing_epub = root / "story.epub"
            existing_epub.write_bytes(b"existing epub")
            config_service = MagicMock()
            config_service.write_config.return_value = str(root / "fanficfare.ini")

            engine = FanFicFareEngine(None, config_service, str(download_dir))
            engine._run_fanficfare = MagicMock(
                side_effect=lambda url, config_path, progress_callback=None, extra_flags=None, input_path=None: {
                    "title": "Story",
                    "output_filename": input_path,
                }
            )

            result = engine.update_epub(
                "https://www.royalroad.com/fiction/123",
                existing_epub,
            )

            call_kwargs = engine._run_fanficfare.call_args.kwargs
            staged_epub = Path(call_kwargs["input_path"])
            self.assertEqual(call_kwargs["extra_flags"], ["--update-epub"])
            self.assertNotEqual(staged_epub, existing_epub)
            self.assertEqual(staged_epub.read_bytes(), existing_epub.read_bytes())
            self.assertEqual(result["file_path"], str(staged_epub))


class TestStoryService(unittest.TestCase):
    def test_update_story_metadata_persists_auto_update_setting(self):
        repo = MagicMock()
        repo.update_full_metadata.return_value = {"id": 10}

        story_service = StoryService(repo, author_repo=None)
        updated = story_service.update_story_metadata(
            story_id=10,
            title="Title",
            author="Author",
            subtitle=None,
            description=None,
            publish_year=None,
            language=None,
            series=None,
            genres=None,
            tags=None,
            source_url=None,
            auto_update=True,
        )

        self.assertEqual(updated, {"id": 10})
        repo.set_story_setting.assert_called_once_with(
            10,
            "auto_update",
            "1",
            category="story",
            type="bool",
        )

    def test_update_story_metadata_persists_telegram_notifications_setting(self):
        repo = MagicMock()
        repo.update_full_metadata.return_value = {"id": 10}

        story_service = StoryService(repo, author_repo=None)
        story_service.update_story_metadata(
            story_id=10,
            title="Title",
            author="Author",
            telegram_notifications=False,
        )

        repo.set_story_setting.assert_called_once_with(
            10,
            "telegram_notifications",
            "0",
            category="story",
            type="bool",
        )


class TestLibrarySyncService(unittest.TestCase):
    def setUp(self):
        self.stories = MagicMock()
        self.download = MagicMock()
        self.settings = MagicMock()
        self.notifier = MagicMock()
        self.sync_service = LibrarySyncService(
            stories=self.stories,
            download=self.download,
            settings=self.settings,
            notifier=self.notifier,
        )

    def test_update_all_limits_to_selected_stories(self):
        self.stories.get_all_stories.return_value = [
            {"id": 1, "source_url": "https://example.com/1"},
            {"id": 2, "source_url": "https://example.com/2"},
        ]
        self.download.update_story.side_effect = [
            {"story_id": 1, "new_chapters": 2},
        ]

        result = self.sync_service.update_all([1])

        self.assertEqual(result["stories_checked"], 1)
        self.assertEqual(result["stories_updated"], 1)
        self.assertEqual(result["new_chapters"], 2)
        self.download.update_story.assert_called_once()

    def test_check_updates_only_pending_stories(self):
        self.stories.get_all_stories.return_value = [
            {"id": 1, "source_url": "https://example.com/1"},
            {"id": 2, "source_url": "https://example.com/2"},
        ]
        self.download.check_story_updates.side_effect = [
            {"story_id": 1, "pending_chapters": 0},
            {"story_id": 2, "pending_chapters": 3},
        ]

        result = self.sync_service.check_updates()

        self.assertEqual(result["stories_checked"], 2)
        self.assertEqual(result["stories_with_updates"], 1)
        self.assertEqual(result["pending_chapters"], 3)
        self.assertEqual(result["stories"][0]["story_id"], 2)


class TestAutoSyncWorker(unittest.IsolatedAsyncioTestCase):
    async def test_run_auto_check_updates_auto_stories_when_pending(self):
        ctx = MagicMock()
        ctx.library_sync = MagicMock()
        ctx.stories = MagicMock()

        ctx.library_sync.auto_sync_enabled.return_value = True
        ctx.stories.get_all_stories.return_value = [
            {"id": 1, "auto_update": True, "source_url": "https://example.com/1"},
            {"id": 2, "auto_update": False, "source_url": "https://example.com/2"},
        ]
        ctx.library_sync.check_updates.return_value = {"pending_chapters": 1}

        await _run_auto_check(ctx)

        ctx.library_sync.check_updates.assert_called_once_with([1])
        ctx.library_sync.update_all.assert_called_once_with([1])

    async def test_run_auto_check_refreshes_covers_without_pending_chapters(self):
        ctx = MagicMock()
        ctx.library_sync = MagicMock()
        ctx.stories = MagicMock()

        ctx.library_sync.auto_sync_enabled.return_value = True
        ctx.stories.get_all_stories.return_value = [
            {"id": 1, "auto_update": True, "source_url": "https://www.royalroad.com/fiction/1"},
        ]
        ctx.library_sync.check_updates.return_value = {"pending_chapters": 0}

        await _run_auto_check(ctx)

        ctx.library_sync.refresh_covers.assert_called_once_with([1])
        ctx.library_sync.update_all.assert_not_called()
