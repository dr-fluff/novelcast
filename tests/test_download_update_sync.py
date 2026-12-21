# novelcast/tests/test_download_update_sync.py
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
        self.epub_lookups = 0

    def get_local_epub_path(self, story_id):
        self.epub_lookups += 1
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
        self.pipeline.chapters_repo.get_by_story.return_value = []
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

        story_id = self.service.add_story("https://example.com/story", download_id="download-test")

        self.assertEqual(story_id, 123)
        self.orchestrator.download.assert_not_called()
        self.notifier.assert_any_call(
            "download_finished",
            {
                "download_id": "download-test",
                "story_id": 123,
                "title": "Existing Story",
            },
        )

    def test_shorter_epub_does_not_fallback_to_title_offsets_for_unknown_series(self):
        self.service.chapter_filter = MagicMock()
        self.service.chapter_filter.get_enabled_regexes.return_value = [
            r"\bchapter\s*:?\s*(\d+)"
        ]

        local_chapters = [
            {
                "chapter_number": number,
                "title": f"The Path of Ascension Chapter {number} - Title {number}",
            }
            for number in range(1, 11)
        ]

        downloaded_chapters = [
            {
                "number": number,
                "label_number": str(number),
                "title": f"The Path of Ascension Chapter {number} - Title {number}",
            }
            for number in range(1, 11)
        ]
        downloaded_chapters.append(
            {
                "number": 11,
                "label_number": "11",
                "title": "Chapter 11 - Unknown Series",
            }
        )

        reconciled = self.service._reconcile_newer_source_chapters(
            downloaded_chapters,
            local_chapters,
            10,
        )

        self.assertIsNone(reconciled)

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

    def test_metadata_json_does_not_override_source_metadata(self):
        with TemporaryDirectory() as directory:
            (Path(directory) / "metadata.json").write_text('{"title": "Stale title"}', encoding="utf-8")
            self.stories_repo.get_by_id.return_value = {"id": 17, "local_path": directory}

            self.service._update_story_metadata(
                17,
                {"title": "Current title", "author": "Writer", "description": "Current description"},
                {"source_url": "https://example.com/story"},
            )

        self.stories_repo.update_full_metadata.assert_called_once()
        metadata = self.stories_repo.update_full_metadata.call_args.kwargs
        self.assertEqual(metadata["title"], "Current title")
        self.assertEqual(metadata["description"], "Current description")

    def test_update_story_metadata_reads_nested_source_and_preserves_missing_fields(self):
        self.stories_repo.get_by_id.return_value = {
            "id": 18,
            "title": "Story",
            "author": "Writer",
            "subtitle": "Existing subtitle",
            "description": "Existing description",
            "publish_year": 2019,
            "language": "English",
            "series_list": ["Existing series"],
            "genres_list": ["Existing genre"],
            "tags_list": ["Existing tag"],
            "source_url": "https://example.com/story",
        }

        self.service._update_story_metadata(
            18,
            {
                "title": "Story",
                "author": "Writer",
                "url": "https://example.com/story",
                "raw": {
                    "description": "<p>Updated description</p>",
                    "genre": ["New genre"],
                },
            },
            {"source_url": "https://example.com/story"},
        )

        metadata = self.stories_repo.update_full_metadata.call_args.kwargs
        self.assertEqual(metadata["description"], "Updated description")
        self.assertEqual(metadata["genres"], ["New genre"])
        self.assertEqual(metadata["subtitle"], "Existing subtitle")
        self.assertEqual(metadata["publish_year"], 2019)
        self.assertEqual(metadata["language"], "English")
        self.assertEqual(metadata["series"], ["Existing series"])
        self.assertEqual(metadata["tags"], ["Existing tag"])

    def test_refresh_metadata_uses_metadata_only_check(self):
        story = {
            "id": 19,
            "title": "Aura Overload",
            "source_url": "https://www.royalroad.com/fiction/149866",
        }
        self.stories_repo.get_story_setting.return_value = None
        self.orchestrator.check_updates.return_value = {
            "title": "Aura Overload",
            "author": "Athog H",
            "url": story["source_url"],
            "raw": {"description": "<p>Story description</p>", "genre": ["Fantasy"]},
        }
        self.stories_repo.get_by_id.return_value = {
            "id": 19,
            "title": "Aura Overload",
            "author": "Athog H",
            "source_url": story["source_url"],
        }
        self.pipeline.write_metadata_file = MagicMock()

        result = self.service.refresh_metadata(story)

        self.assertEqual(result["title"], "Aura Overload")
        self.orchestrator.check_updates.assert_called_once_with(story["source_url"], story_match=None)
        self.orchestrator.download.assert_not_called()
        self.pipeline.write_metadata_file.assert_called_once_with(19)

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

        def download_with_progress(*args, **kwargs):
            kwargs["progress_callback"]("Fetching chapters", 45)
            return raw

        self.orchestrator.download.side_effect = download_with_progress

        result = self.service.update_story(story)

        self.assertEqual(result["story_id"], 101)
        self.assertEqual(result["new_chapters"], 1)
        self.assertEqual(result["chapter_numbers"], [2])
        self.assertEqual(self.pipeline.persist_calls, [])
        self.assertEqual(len(self.pipeline.append_calls), 1)
        self.service.telegram.notify_story_updated.assert_not_called()
        self.assertNotIn("existing_epub", self.orchestrator.download.call_args.kwargs)
        self.assertEqual(self.pipeline.epub_lookups, 0)
        self.notifier.assert_any_call(
            "update_download_progress",
            {
                "story_id": 101,
                "title": "Story",
                "message": "Fetching chapters",
                "progress": 45,
                "indeterminate": False,
            },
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

    def test_up_to_date_story_refreshes_metadata_from_metadata_check(self):
        story = {"id": 112, "source_url": "https://example.com/story", "title": "Story"}
        self.orchestrator.check_updates.return_value = {
            "title": "Story",
            "author": "Writer",
            "url": story["source_url"],
            "zchapters": [1, 2],
            "raw": {
                "description": "<p>Story description</p>",
                "genre": ["Fantasy"],
            },
        }
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = [1, 2]
        self.stories_repo.get_by_id.return_value = {
            "id": 112,
            "title": "Story",
            "author": "Writer",
            "source_url": story["source_url"],
        }

        result = self.service.update_story(story)

        self.assertTrue(result["up_to_date"])
        self.orchestrator.download.assert_not_called()
        metadata = self.stories_repo.update_full_metadata.call_args.kwargs
        self.assertEqual(metadata["description"], "Story description")
        self.assertEqual(metadata["genres"], ["Fantasy"])

    def test_update_story_ignores_local_epub_when_online_check_is_shorter_than_local_library(self):
        story = {"id": 103, "source_url": "https://example.com/story", "title": "Story"}
        self.orchestrator.check_updates.return_value = {"zchapters": [1, 2]}
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = [1, 2, 3]
        self.pipeline.local_epub_path = Path("/library/story/stale.epub")
        self.orchestrator.download.return_value = {
            "url": story["source_url"],
            "title": "Story",
            "file_path": None,
        }
        self.parser.parse.return_value = {
            "title": "Story",
            "chapters": [{"number": 1}, {"number": 2}, {"number": 3}],
        }
        self.stories_repo.get_by_id.return_value = {"id": 103, "local_path": None}

        result = self.service.update_story(story)

        self.assertNotIn("up_to_date", result)
        self.assertEqual(result["new_chapters"], 0)
        self.orchestrator.download.assert_called_once()
        self.assertNotIn("existing_epub", self.orchestrator.download.call_args.kwargs)
        self.assertEqual(self.pipeline.epub_lookups, 0)

    def test_update_story_saves_large_sequential_updates_in_configured_batches(self):
        source_url = "https://www.royalroad.com/fiction/123"
        story = {"id": 120, "source_url": source_url, "title": "Story", "telegram_notifications": False}
        local_chapters = [{"chapter_number": number, "title": f"Chapter {number}"} for number in range(1, 101)]
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = list(range(1, 101))
        self.pipeline.chapters_repo.get_by_story.return_value = local_chapters
        self.orchestrator.supports_chapter_ranges.return_value = True
        self.orchestrator.check_updates.return_value = {
            "title": "Story",
            "author": "Writer",
            "url": source_url,
            "raw": {
                "numChapters": 305,
                "zchapters": [[305, {"title": "Chapter 305"}]],
            },
        }
        self.settings_service.get.return_value = MagicMock(value=100)
        self.stories_repo.get_by_id.return_value = {
            "id": 120,
            "title": "Story",
            "author": "Writer",
            "source_url": source_url,
        }

        ranges = [(101, 200), (201, 300), (301, 305)]

        def download_range_with_progress(source_url, start, end, progress_callback=None):
            progress_callback("Fetching chapters", 60)
            return {
                "url": source_url,
                "file_path": f"/tmp/batch-{start}.epub",
                "range": (start, end),
            }

        self.orchestrator.download_chapter_range.side_effect = download_range_with_progress

        def parse_batch(raw):
            start, end = raw["range"]
            return {
                "title": "Story",
                "author": "Writer",
                "chapters": [
                    {"number": index, "title": f"Chapter {chapter_number}"}
                    for index, chapter_number in enumerate(range(start, end + 1), start=1)
                ],
            }

        self.parser.parse.side_effect = parse_batch

        result = self.service.update_story(story)

        self.assertEqual(result["new_chapters"], 205)
        self.assertEqual(result["chapter_numbers"], list(range(101, 306)))
        self.assertEqual(
            [call.args[1:] for call in self.orchestrator.download_chapter_range.call_args_list],
            ranges,
        )
        self.assertEqual(len(self.pipeline.append_calls), 3)
        self.assertEqual(self.pipeline.persist_calls, [])
        self.orchestrator.download.assert_not_called()
        progress_values = [
            call.args[1]["progress"]
            for call in self.notifier.call_args_list
            if call.args[0] == "update_download_progress"
        ]
        self.assertEqual(progress_values, [20, 53, 87])

    def test_update_story_resumes_range_mode_for_small_updates_after_batch_sync(self):
        source_url = "https://www.royalroad.com/fiction/123"
        local_chapters = [{"chapter_number": number, "title": f"Chapter {number}"} for number in range(1, 101)]
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = list(range(1, 101))
        self.pipeline.chapters_repo.get_by_story.return_value = local_chapters
        self.orchestrator.supports_chapter_ranges.return_value = True
        self.stories_repo.get_story_setting.return_value = "1"
        self.settings_service.get.return_value = MagicMock(value=100)

        ranges = self.service._chapter_update_batch_ranges(
            120,
            source_url,
            {
                "story_id": 120,
                "chapter_numbers": [101, 102, 103],
                "online_chapters": 103,
                "source_latest_number": 103,
                "local_latest_number": 100,
            },
        )

        self.assertEqual(ranges, [(101, 103)])

    def _range_update_check(self, pending, online_chapters, **extra):
        return {
            "story_id": 120,
            "chapter_numbers": pending,
            "online_chapters": online_chapters,
            **extra,
        }

    def test_small_update_downloads_only_the_missing_chapters_without_the_epub(self):
        source_url = "https://www.royalroad.com/fiction/123"
        story = {"id": 120, "source_url": source_url, "title": "Story", "telegram_notifications": False}
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = list(range(1, 11))
        self.pipeline.chapters_repo.get_by_story.return_value = [
            {"chapter_number": number, "title": f"Chapter {number}"} for number in range(1, 11)
        ]
        self.pipeline.local_epub_path = Path("/library/story/story.epub")
        self.orchestrator.supports_chapter_ranges.return_value = True
        self.orchestrator.check_updates.return_value = {
            "title": "Story",
            "author": "Writer",
            "url": source_url,
            "raw": {"numChapters": 12, "zchapters": [[12, {"title": "Chapter 12"}]]},
        }
        self.settings_service.get.return_value = MagicMock(value=100)
        self.stories_repo.get_by_id.return_value = {"id": 120, "title": "Story", "author": "Writer"}
        self.orchestrator.download_chapter_range.return_value = {"url": source_url, "file_path": None}
        self.parser.parse.return_value = {
            "title": "Story",
            "chapters": [
                {"number": 1, "title": "Chapter 11"},
                {"number": 2, "title": "Chapter 12"},
            ],
        }

        result = self.service.update_story(story)

        self.assertEqual(result["chapter_numbers"], [11, 12])
        self.assertEqual(
            [call.args[1:] for call in self.orchestrator.download_chapter_range.call_args_list],
            [(11, 12)],
        )
        self.orchestrator.download.assert_not_called()
        self.assertEqual(self.pipeline.epub_lookups, 0)
        self.assertIsNone(self.pipeline.append_calls[0][1]["source_file_path"])

    def test_range_planning_ignores_epub_staleness_and_label_arithmetic(self):
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = set(range(1, 101))
        self.orchestrator.supports_chapter_ranges.return_value = True
        self.settings_service.get.return_value = MagicMock(value=100)

        ranges = self.service._chapter_update_batch_ranges(
            120,
            "https://www.royalroad.com/fiction/123",
            self._range_update_check(
                [101, 102, 103],
                103,
                # Title numbers that do not line up with the listing no longer block a range download.
                source_latest_number=110,
                local_latest_number=100,
            ),
        )

        self.assertEqual(ranges, [(101, 103)])
        self.stories_repo.get_story_setting.assert_not_called()

    def test_range_planning_does_not_trust_library_numbers_with_gaps(self):
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = set(range(1, 101)) - {51}
        self.orchestrator.supports_chapter_ranges.return_value = True
        self.settings_service.get.return_value = MagicMock(value=100)

        ranges = self.service._chapter_update_batch_ranges(
            120,
            "https://www.royalroad.com/fiction/123",
            self._range_update_check([51, 101, 102], 102),
        )

        self.assertIsNone(ranges)

    def test_range_planning_rejects_numbers_that_do_not_match_source_titles(self):
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = set(range(1, 11))
        self.pipeline.chapters_repo.get_by_story.return_value = [
            {"chapter_number": number, "title": f"Chapter {number}"} for number in range(1, 11)
        ]
        self.orchestrator.supports_chapter_ranges.return_value = True
        self.settings_service.get.return_value = MagicMock(value=100)
        listing = [{"number": n, "source_position": n, "title": f"Chapter {n + 5}"} for n in range(1, 13)]

        ranges = self.service._chapter_update_batch_ranges(
            120,
            "https://www.royalroad.com/fiction/123",
            self._range_update_check([11, 12], 12, source_chapters=listing),
        )

        self.assertIsNone(ranges)

    def test_range_planning_splits_long_runs_by_batch_size(self):
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = set(range(1, 11))
        self.orchestrator.supports_chapter_ranges.return_value = True
        self.settings_service.get.return_value = MagicMock(value=4)

        ranges = self.service._chapter_update_batch_ranges(
            120,
            "https://www.royalroad.com/fiction/123",
            self._range_update_check(list(range(11, 21)), 20),
        )

        self.assertEqual(ranges, [(11, 14), (15, 18), (19, 20)])

    def test_range_planning_falls_back_to_full_download_without_range_support_or_pending(self):
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = set(range(1, 11))
        self.settings_service.get.return_value = MagicMock(value=100)
        check = self._range_update_check([11], 11)

        self.orchestrator.supports_chapter_ranges.return_value = False
        self.assertIsNone(self.service._chapter_update_batch_ranges(120, "https://example.com/s", check))

        self.orchestrator.supports_chapter_ranges.return_value = True
        self.assertIsNone(
            self.service._chapter_update_batch_ranges(120, "https://example.com/s", self._range_update_check([], 10))
        )
        self.assertIsNone(self.service._chapter_update_batch_ranges(120, "https://example.com/s", {}))

    def test_range_batches_are_numbered_by_source_position(self):
        source_url = "https://www.royalroad.com/fiction/123"
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = set(range(1, 101)) - {51}
        self.orchestrator.download_chapter_range.side_effect = [
            {"url": source_url, "file_path": None, "range": (51, 51)},
            {"url": source_url, "file_path": None, "range": (101, 102)},
        ]
        self.parser.parse.side_effect = lambda raw: {
            "title": "Story",
            "chapters": [
                {"number": index, "title": f"Chapter {raw['range'][0] + index - 1}"}
                for index in range(1, raw["range"][1] - raw["range"][0] + 2)
            ],
        }

        new_chapters, _ = self.service._download_chapter_batches(
            120,
            source_url,
            [(51, 51), (101, 102)],
            {},
            {"title": "Story"},
            {"source_latest_number": 102},
        )

        self.assertEqual(new_chapters, [51, 101, 102])

    def _removed_chapters_setup(self, source_titles):
        source_url = "https://www.royalroad.com/fiction/123"
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = set(range(1, 11))
        self.pipeline.chapters_repo.get_by_story.return_value = [
            {"chapter_number": number, "title": f"Chapter {number}"} for number in range(1, 11)
        ]
        self.orchestrator.supports_chapter_ranges.return_value = True
        self.orchestrator.check_updates.return_value = {
            "title": "Story",
            "author": "Writer",
            "url": source_url,
            "chapters": [
                {"number": position, "title": title} for position, title in enumerate(source_titles, start=1)
            ],
        }
        self.settings_service.get.return_value = MagicMock(value=100)
        self.stories_repo.get_by_id.return_value = {"id": 130, "title": "Story", "author": "Writer"}
        return {"id": 130, "source_url": source_url, "title": "Story", "telegram_notifications": False}

    def test_removed_old_chapters_only_download_chapters_missing_from_the_library(self):
        # The author deleted chapters 1-5, so the source listing is shorter than the library.
        story = self._removed_chapters_setup([f"Chapter {number}" for number in range(6, 13)])
        self.orchestrator.download_chapter_range.return_value = {"url": story["source_url"], "file_path": None}
        self.parser.parse.return_value = {
            "title": "Story",
            "chapters": [
                {"number": 1, "title": "Chapter 11"},
                {"number": 2, "title": "Chapter 12"},
            ],
        }

        result = self.service.update_story(story)

        self.assertEqual(result["chapter_numbers"], [11, 12])
        self.assertEqual(
            [call.args[1:] for call in self.orchestrator.download_chapter_range.call_args_list],
            [(6, 7)],
        )
        self.orchestrator.download.assert_not_called()
        self.assertEqual(self.pipeline.epub_lookups, 0)

    def test_library_numbers_that_differ_from_source_positions_do_not_redownload_known_chapters(self):
        story = self._removed_chapters_setup([f"Chapter {number}" for number in range(6, 15)])
        # Chapters 6-10 are stored under label-style numbers 213-217, not their source positions.
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = {1, 2, 3, 4, 5, 213, 214, 215, 216, 217}
        self.pipeline.chapters_repo.get_by_story.return_value = [
            {"chapter_number": number, "title": f"Chapter {chapter}"}
            for number, chapter in [(1, 1), (2, 2), (3, 3), (4, 4), (5, 5)]
            + [(213, 6), (214, 7), (215, 8), (216, 9), (217, 10)]
        ]
        self.orchestrator.download_chapter_range.return_value = {"url": story["source_url"], "file_path": None}
        self.parser.parse.return_value = {
            "title": "Story",
            "chapters": [{"number": n, "title": f"Chapter {n + 10}"} for n in range(1, 5)],
        }

        result = self.service.update_story(story)

        self.assertEqual(
            [call.args[1:] for call in self.orchestrator.download_chapter_range.call_args_list],
            [(6, 9)],
        )
        self.assertEqual(result["chapter_numbers"], [218, 219, 220, 221])
        self.orchestrator.download.assert_not_called()

    def test_chapters_after_the_last_known_title_are_fetched_when_reconciliation_is_ambiguous(self):
        story = self._removed_chapters_setup([f"Saga Chapter {number}" for number in range(3, 10)])
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = {1, 2, 3, 50, 51, 52}
        self.pipeline.chapters_repo.get_by_story.return_value = [
            {"chapter_number": number, "title": f"Saga Chapter {chapter}"}
            for number, chapter in [(1, 1), (2, 2), (3, 3), (50, 4), (51, 5), (52, 6)]
        ]
        self.orchestrator.download_chapter_range.return_value = {"url": story["source_url"], "file_path": None}
        self.parser.parse.return_value = {
            "title": "Story",
            "chapters": [{"number": n, "title": f"Saga Chapter {n + 6}"} for n in range(1, 4)],
        }

        result = self.service.update_story(story)

        self.assertEqual(
            [call.args[1:] for call in self.orchestrator.download_chapter_range.call_args_list],
            [(5, 7)],
        )
        self.assertEqual(result["chapter_numbers"], [53, 54, 55])
        self.orchestrator.download.assert_not_called()

    def test_everything_in_the_source_listing_is_already_known_means_no_download(self):
        story = self._removed_chapters_setup([f"Chapter {number}" for number in range(3, 11)])
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 300}
        self.pipeline.chapters_repo.get_by_story.return_value = [
            {"chapter_number": n, "title": f"Chapter {n}"} for n in range(1, 11)
        ]

        result = self.service.update_story(story)

        self.assertEqual(result["new_chapters"], 0)
        self.orchestrator.download_chapter_range.assert_not_called()
        self.orchestrator.download.assert_not_called()

    def test_unalignable_source_listing_still_falls_back_to_a_full_download(self):
        story = self._removed_chapters_setup(["Intro", "Side story", "Chapter 12"])
        self.orchestrator.download.return_value = {"url": story["source_url"], "file_path": None}
        self.parser.parse.return_value = {
            "title": "Story",
            "chapters": [{"number": 1, "title": "Intro"}, {"number": 2, "title": "Side story"}],
        }

        with self.assertRaises(RuntimeError):
            self.service.update_story(story)

        self.orchestrator.download_chapter_range.assert_not_called()
        self.orchestrator.download.assert_called_once()
        self.assertNotIn("existing_epub", self.orchestrator.download.call_args.kwargs)

    def test_ranged_epub_extra_title_page_item_is_dropped_by_matching_source_titles(self):
        source_url = "https://www.royalroad.com/fiction/118891"
        listing = [
            {"number": n, "source_position": n, "title": f"{n + 155} - Title {n}"} for n in range(1, 78)
        ]
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = set(range(1, 229))
        self.orchestrator.download_chapter_range.return_value = {"url": source_url, "file_path": None}
        self.parser.parse.return_value = {
            "title": "Story",
            "chapters": [{"number": 1, "title": "Story (Ch 74-77)"}]
            + [
                {"number": index + 2, "title": f"{position + 155} - Title {position}"}
                for index, position in enumerate(range(74, 78))
            ],
        }

        new_chapters, _ = self.service._download_chapter_batches(
            120,
            source_url,
            [(74, 77)],
            {},
            {"title": "Story"},
            {"source_chapters": listing},
            number_map={74: 229, 75: 230, 76: 231, 77: 232},
        )

        self.assertEqual(new_chapters, [229, 230, 231, 232])
        appended = self.pipeline.append_calls[0][1]["chapters"]
        self.assertEqual([chapter["number"] for chapter in appended], [229, 230, 231, 232])
        self.assertEqual(appended[0]["title"], "229 - Title 74")

    def test_ranged_epub_with_unexpected_titles_is_still_rejected(self):
        source_url = "https://www.royalroad.com/fiction/118891"
        listing = [{"number": n, "source_position": n, "title": f"Chapter {n}"} for n in range(1, 11)]
        self.orchestrator.download_chapter_range.return_value = {"url": source_url, "file_path": None}
        self.parser.parse.return_value = {
            "title": "Story",
            "chapters": [{"number": n, "title": f"Something else {n}"} for n in range(1, 6)],
        }

        with self.assertRaisesRegex(RuntimeError, "could not be safely aligned"):
            self.service._download_chapter_batches(
                120,
                source_url,
                [(7, 10)],
                {},
                {"title": "Story"},
                {"source_chapters": listing},
            )

        self.assertEqual(self.pipeline.append_calls, [])

    def _patreon_update_setup(self, local_titles, parsed_titles):
        source_url = "https://www.patreon.com/mashtonxx"
        story = {"id": 140, "source_url": source_url, "title": "Story", "telegram_notifications": False}
        self.pipeline.chapters_repo.get_by_story.return_value = [
            {"id": 900 + number, "chapter_number": number, "title": title}
            for number, title in enumerate(local_titles, start=1)
        ]
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = set(range(1, len(local_titles) + 1))
        self.orchestrator.check_updates.side_effect = RuntimeError("no metadata-only check for Patreon")
        self.orchestrator.download.return_value = {"format": "patreon", "url": source_url, "title": "Story"}
        self.parser.parse.return_value = {
            "title": "Story",
            "chapters": [{"number": n, "title": title} for n, title in enumerate(parsed_titles, start=1)],
        }
        self.stories_repo.get_by_id.return_value = {"id": 140, "local_path": None}
        self.stories_repo.update_full_metadata.return_value = {"id": 140}
        return story

    def test_patreon_update_renumbers_stored_chapters_before_appending(self):
        old_order = ["Chapter 1", "Chapter 2", "#2 Chapter 43", "Chapter 3"]
        new_order = ["Chapter 1", "Chapter 2", "Chapter 3", "#2 Chapter 43", "Chapter 44"]
        story = self._patreon_update_setup(old_order, new_order)
        appended_before_renumber = []
        self.pipeline.chapters_repo.renumber.side_effect = lambda *args: appended_before_renumber.append(
            len(self.pipeline.append_calls)
        )

        self.service.update_story(story)

        self.pipeline.chapters_repo.renumber.assert_called_once_with(140, {903: 4, 904: 3})
        self.assertEqual(appended_before_renumber, [0])
        self.assertEqual(len(self.pipeline.append_calls), 1)

    def test_patreon_update_does_not_renumber_when_numbers_already_match(self):
        titles = ["Chapter 1", "Chapter 2", "Chapter 3"]
        story = self._patreon_update_setup(titles, titles + ["Chapter 4"])

        self.service.update_story(story)

        self.pipeline.chapters_repo.renumber.assert_not_called()

    def test_patreon_update_leaves_stored_chapters_alone_when_titles_are_ambiguous(self):
        story = self._patreon_update_setup(
            ["Interlude", "Interlude", "Chapter 3"],
            ["Chapter 3", "Interlude", "Interlude"],
        )

        self.service.update_story(story)

        # Renumbering "Chapter 3" to 1 would collide with the duplicate "Interlude" titles, so the
        # download is numbered to match what is stored instead.
        self.pipeline.chapters_repo.renumber.assert_not_called()
        appended = self.pipeline.append_calls[0][1]["chapters"]
        self.assertEqual([(c["title"], c["number"]) for c in appended], [
            ("Chapter 3", 3),
            ("Interlude", 1),
            ("Interlude", 2),
        ])

    def test_narrowing_the_filter_never_touches_stored_chapters_and_only_adds_new_posts(self):
        # "Audio Draft 2" is stored but no longer matches the filter, so it is missing from the download.
        story = self._patreon_update_setup(
            ["Chapter 1", "Chapter 2", "Audio Draft 2", "Chapter 3"],
            ["Chapter 1", "Chapter 2", "Chapter 3", "Chapter 4"],
        )

        self.service.update_story(story)

        self.pipeline.chapters_repo.renumber.assert_not_called()
        appended = self.pipeline.append_calls[0][1]["chapters"]
        self.assertEqual(
            [(c["title"], c["number"]) for c in appended],
            [("Chapter 1", 1), ("Chapter 2", 2), ("Chapter 3", 4), ("Chapter 4", 5)],
        )

    def test_non_patreon_downloads_are_never_renumbered(self):
        story = self._patreon_update_setup(["Chapter 2", "Chapter 1"], ["Chapter 1", "Chapter 2"])
        self.orchestrator.download.return_value = {"format": "fanficfare", "url": story["source_url"]}

        self.service.update_story(story)

        self.pipeline.chapters_repo.renumber.assert_not_called()

    def test_completed_batches_remain_saved_when_a_later_range_fails(self):
        source_url = "https://www.royalroad.com/fiction/123"
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = list(range(1, 101))
        self.orchestrator.download_chapter_range.side_effect = [
            {"url": source_url, "file_path": "/tmp/first-batch.epub"},
            RuntimeError("network interrupted"),
        ]
        self.parser.parse.return_value = {
            "title": "Story",
            "chapters": [
                {"number": 1, "title": "Chapter 101"},
                {"number": 2, "title": "Chapter 102"},
            ],
        }

        with self.assertRaisesRegex(RuntimeError, "network interrupted"):
            self.service._download_chapter_batches(
                120,
                source_url,
                [(101, 102), (103, 104)],
                {},
                {"title": "Story"},
                {"source_latest_number": 104},
            )

        self.assertEqual(len(self.pipeline.append_calls), 1)
        self.assertEqual(
            [chapter["number"] for chapter in self.pipeline.append_calls[0][1]["chapters"]],
            [101, 102],
        )
        self.stories_repo.set_story_setting.assert_called_once()

    def test_update_story_preserves_library_when_fresh_epub_is_still_incomplete(self):
        with TemporaryDirectory() as download_dir:
            story = {"id": 107, "source_url": "https://example.com/story", "title": "Story"}
            failed_epub = Path(download_dir) / "incomplete.epub"
            failed_epub.write_bytes(b"incomplete epub")
            self.orchestrator.check_updates.return_value = {"zchapters": [1, 2]}
            self.pipeline.chapters_repo.get_chapter_numbers.return_value = list(range(1, 212))
            self.orchestrator.download.return_value = {
                "url": story["source_url"],
                "title": "Story",
                "file_path": str(failed_epub),
            }
            self.parser.parse.return_value = {
                "title": "Story",
                "chapters": [{"number": number} for number in range(1, 72)],
            }

            with self.assertRaisesRegex(RuntimeError, "Existing chapters were preserved"):
                self.service.update_story(story)

            self.assertFalse(failed_epub.exists())
            self.assertEqual(self.pipeline.append_calls, [])
            self.assertEqual(self.pipeline.persist_calls, [])
            self.stories_repo.update_full_metadata.assert_not_called()

    def test_update_cleanup_keeps_epubs_inside_the_saved_story_directory(self):
        with TemporaryDirectory() as temp_dir:
            story_dir = Path(temp_dir) / "Author" / "Story"
            story_dir.mkdir(parents=True)
            saved_epub = story_dir / "Story.epub"
            saved_epub.write_bytes(b"saved epub")
            self.stories_repo.get_by_id.return_value = {"local_path": str(story_dir)}

            self.service._cleanup_update_staging(str(saved_epub), story_id=107)

            self.assertTrue(saved_epub.exists())

    def test_update_story_appends_title_verified_chapters_from_shorter_epub(self):
        story = {
            "id": 111,
            "source_url": "https://example.com/story",
            "title": "Story",
            "telegram_notifications": False,
        }
        source_labels = list(range(617, 735))
        local_chapters = [{"chapter_number": number, "title": f"Chapter {number}"} for number in range(1, 716)]
        self.orchestrator.check_updates.return_value = {
            "numChapters": 119,
            "raw": {"zchapters": [[119, {"title": "Chapter 734"}]]},
        }
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = list(range(1, 716))
        self.pipeline.chapters_repo.get_by_story.return_value = local_chapters
        self.orchestrator.download.return_value = {
            "url": story["source_url"],
            "title": "Story",
            "file_path": "/downloads/fresh.epub",
        }
        self.parser.parse.return_value = {
            "title": "Story",
            "chapters": [
                {"number": index, "title": f"Chapter {number}"} for index, number in enumerate(source_labels, start=1)
            ],
        }

        result = self.service.update_story(story)

        self.assertEqual(result["chapter_numbers"], list(range(716, 735)))
        self.assertEqual(len(self.pipeline.append_calls), 1)
        self.assertEqual(self.pipeline.persist_calls, [])
        appended = self.pipeline.append_calls[0][1]
        self.assertEqual(
            [chapter["number"] for chapter in appended["chapters"]],
            list(range(716, 735)),
        )
        self.assertIsNone(appended["source_file_path"])

    def test_update_story_aligns_shorter_epub_with_different_chapter_number_formatting(self):
        story = {
            "id": 113,
            "source_url": "https://example.com/story",
            "title": "Story",
            "telegram_notifications": False,
        }
        source_labels = list(range(617, 735))
        local_chapters = [
            {"chapter_number": number, "title": f"Chapter {number} - Title {number}"} for number in range(1, 716)
        ]
        self.orchestrator.check_updates.return_value = {
            "numChapters": 119,
            "raw": {"zchapters": [[119, {"title": "Chapter 734 - Title 734"}]]},
        }
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = list(range(1, 716))
        self.pipeline.chapters_repo.get_by_story.return_value = local_chapters
        self.orchestrator.download.return_value = {
            "url": story["source_url"],
            "title": "Story",
            "file_path": "/downloads/fresh.epub",
        }
        self.parser.parse.return_value = {
            "title": "Story",
            "chapters": [
                {"number": index, "title": f"{number}: Title {number}"}
                for index, number in enumerate(source_labels, start=1)
            ],
        }

        result = self.service.update_story(story)

        self.assertEqual(result["chapter_numbers"], list(range(716, 735)))
        appended = self.pipeline.append_calls[0][1]
        self.assertEqual(
            [chapter["number"] for chapter in appended["chapters"]],
            list(range(716, 735)),
        )
        self.assertIsNone(appended["source_file_path"])

    def test_update_story_reconciles_shorter_epub_without_latest_title_metadata(self):
        story = {
            "id": 114,
            "source_url": "https://example.com/story",
            "title": "Story",
            "telegram_notifications": False,
        }
        local_chapters = [
            {"chapter_number": number, "title": f"Chapter {number} - Title {number}"} for number in range(1, 251)
        ]
        self.orchestrator.check_updates.return_value = {"zchapters": [1, 2]}
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = list(range(1, 251))
        self.pipeline.chapters_repo.get_by_story.return_value = local_chapters
        self.orchestrator.download.return_value = {
            "url": story["source_url"],
            "title": "Story",
            "file_path": "/downloads/fresh.epub",
        }
        self.parser.parse.return_value = {
            "title": "Story",
            "chapters": [
                {"number": index, "title": f"Chapter {number} - Title {number}"}
                for index, number in enumerate(range(247, 255), start=1)
            ],
        }

        result = self.service.update_story(story)

        self.assertEqual(result["chapter_numbers"], [251, 252, 253, 254])
        appended = self.pipeline.append_calls[0][1]
        self.assertEqual(
            [chapter["number"] for chapter in appended["chapters"]],
            [251, 252, 253, 254],
        )
        self.assertIsNone(appended["source_file_path"])

    def test_shorter_epub_reconciles_using_captured_db_chapter_labels(self):
        self.service.chapter_filter = MagicMock()
        self.service.chapter_filter.get_enabled_regexes.return_value = [r"\bchapter\s*:?\s*(\d+)"]
        local_chapters = [
            {
                "chapter_number": 529,
                "label_number": None,
                "title": "The Path of Ascension Chapter 529 - Current Anchor",
            },
        ]
        downloaded_chapters = [
            {
                "number": index,
                "label_number": str(label),
                "title": f"The Path of Ascension Chapter {label} - "
                f"{'Current Anchor' if label == 529 else f'New {label}'}",
            }
            for index, label in enumerate(range(529, 542), start=190)
        ]

        reconciled = self.service._reconcile_newer_source_chapters(downloaded_chapters, local_chapters, 529)

        self.assertIsNotNone(reconciled)
        self.assertEqual([chapter["number"] for chapter in reconciled], list(range(530, 542)))
        self.assertEqual([chapter["label_number"] for chapter in reconciled], [str(n) for n in range(530, 542)])

    def test_shorter_epub_reconciliation_ignores_interleaved_spin_off_chapters(self):
        self.service.chapter_filter = MagicMock()
        self.service.chapter_filter.get_enabled_regexes.return_value = [
            r"\bchapter\s*:?\s*(\d+)"
        ]

        local_chapters = [
            {
                "chapter_number": 529,
                "label_number": None,
                "title": "The Path of Ascension Chapter 529 - Current Anchor",
            },
        ]

        downloaded_chapters = [
            {
                "number": 190,
                "label_number": "529",
                "title": "The Path of Ascension Chapter 529 - Current Anchor",
            },
            {
                "number": 191,
                "label_number": "1",
                "title": "PoA The Concept of Death Chapter 1",
            },
            {
                "number": 192,
                "label_number": "530",
                "title": "The Path of Ascension Chapter 530 - New Chapter",
            },
            {
                "number": 193,
                "label_number": "2",
                "title": "PoA The Concept of Death Chapter 2",
            },
            {
                "number": 194,
                "label_number": "531",
                "title": "The Path of Ascension Chapter 531 - Another New Chapter",
            },
        ]

        reconciled = self.service._reconcile_newer_source_chapters(
            downloaded_chapters,
            local_chapters,
            529,
        )

        self.assertIsNotNone(reconciled)
        self.assertEqual(
            [chapter["number"] for chapter in reconciled],
            [530, 531],
        )
        self.assertEqual(
            [chapter["label_number"] for chapter in reconciled],
            ["530", "531"],
        )
        self.assertTrue(
            all("Concept of Death" not in chapter["title"] for chapter in reconciled)
        )

    def test_shorter_epub_reconciliation_rejects_unidentified_chapters_when_series_is_known(self):
        self.service.chapter_filter = MagicMock()
        self.service.chapter_filter.get_enabled_regexes.return_value = [
            r"\bchapter\s*:?\s*(\d+)"
        ]

        local_chapters = [
            {
                "chapter_number": 529,
                "title": "The Path of Ascension Chapter 529 - Current Anchor",
            },
        ]

        downloaded_chapters = [
            {
                "number": 190,
                "label_number": "529",
                "title": "The Path of Ascension Chapter 529 - Current Anchor",
            },
            {
                "number": 191,
                "label_number": "530",
                "title": "Chapter 530 - Unknown Series Identity",
            },
        ]

        reconciled = self.service._reconcile_newer_source_chapters(
            downloaded_chapters,
            local_chapters,
            529,
        )

        self.assertIsNone(reconciled)

    def test_shorter_epub_aligns_unique_captured_label_after_title_edit(self):
        self.service.chapter_filter = MagicMock()
        self.service.chapter_filter.get_enabled_regexes.return_value = [r"\bchapter\s*:?\s*(\d+)"]
        local_chapters = [
            {"chapter_number": number, "title": f"Chapter {number} - Old title {number}"} for number in range(1, 41)
        ]
        downloaded_chapters = [
            {
                "number": index,
                "title": f"Chapter {number} - {'Revised title' if number == 40 else f'New title {number}'}",
            }
            for index, number in enumerate(range(37, 44), start=1)
        ]

        reconciled = self.service._reconcile_newer_source_chapters(
            downloaded_chapters,
            local_chapters,
            40,
        )

        self.assertEqual([chapter["number"] for chapter in reconciled], [41, 42, 43])

    def test_update_story_accepts_safely_aligned_shorter_epub_with_no_new_chapters(self):
        story = {
            "id": 115,
            "source_url": "https://example.com/story",
            "title": "Story",
            "telegram_notifications": False,
        }
        local_chapters = [
            {"chapter_number": number, "title": f"Chapter {number} - Title {number}"} for number in range(1, 251)
        ]
        self.orchestrator.check_updates.return_value = {"zchapters": [1, 2]}
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = list(range(1, 251))
        self.pipeline.chapters_repo.get_by_story.return_value = local_chapters
        self.orchestrator.download.return_value = {
            "url": story["source_url"],
            "title": "Story",
            "file_path": "/downloads/fresh.epub",
        }
        self.parser.parse.return_value = {
            "title": "Story",
            "chapters": [
                {"number": index, "title": f"Chapter {number} - Title {number}"}
                for index, number in enumerate(range(243, 251), start=1)
            ],
        }

        result = self.service.update_story(story)

        self.assertEqual(result["new_chapters"], 0)
        self.assertEqual(result["chapter_numbers"], [])
        self.assertEqual(len(self.pipeline.append_calls), 1)
        self.assertEqual(self.pipeline.append_calls[0][1]["chapters"], [])
        self.assertIsNone(self.pipeline.append_calls[0][1]["source_file_path"])
        self.assertEqual(self.pipeline.persist_calls, [])

    def test_update_story_prefers_recent_title_anchors_over_more_early_anchors(self):
        local_chapters = [
            {"chapter_number": number, "title": f"Chapter {number} - Title {number}"} for number in range(1, 249)
        ]
        local_chapters.extend(
            [
                {
                    "chapter_number": 249,
                    "title": "[BOOK 5 FINALE] Chapter 250 - Freddy's Death (part 1)",
                },
                {
                    "chapter_number": 250,
                    "title": "[BOOK 5 FINALE] Chapter 250 - Freddy's Death (part 2)",
                },
            ]
        )
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = list(range(1, 251))
        reconciled = self.service._reconcile_newer_source_chapters(
            [{"number": number, "title": f"Chapter {number} - Title {number}"} for number in range(1, 7)]
            + [
                {
                    "number": 7,
                    "title": "[BOOK 5 FINALE] Chapter 250 - Freddy's Death (part 1)",
                },
                {
                    "number": 8,
                    "title": "[BOOK 5 FINALE] Chapter 250 - Freddy's Death (part 2)",
                },
            ],
            local_chapters,
            250,
        )

        self.assertEqual(reconciled, [])

    def test_check_story_updates_prefers_explicit_chapter_count(self):
        story = {"id": 105, "source_url": "https://example.com/story"}
        self.orchestrator.check_updates.return_value = {
            "chapters": [{"number": number} for number in range(1, 161)],
            "raw": {"numChapters": 1438},
        }
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = list(range(1, 1411))

        result = self.service.check_story_updates(story)

        self.assertEqual(result["online_chapters"], 1438)
        self.assertEqual(result["pending_chapters"], 28)
        self.assertFalse(result["requires_full_update"])

    def test_update_story_never_looks_at_the_local_epub(self):
        story = {"id": 106, "source_url": "https://example.com/story", "title": "Story"}
        self.orchestrator.check_updates.return_value = {"zchapters": [1, 2, 3]}
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = [1, 2]
        self.pipeline.local_epub_path = Path("/library/story/Story_Conflicted_copy.epub")
        self.orchestrator.download.return_value = {
            "url": story["source_url"],
            "title": "Story",
            "file_path": None,
        }
        self.parser.parse.return_value = {
            "title": "Story",
            "chapters": [{"number": 1}, {"number": 2}, {"number": 3}],
        }
        self.stories_repo.get_by_id.return_value = {"id": 106, "local_path": None}

        self.service.update_story(story)

        self.assertNotIn("existing_epub", self.orchestrator.download.call_args.kwargs)
        self.assertEqual(self.pipeline.epub_lookups, 0)

    def test_check_story_updates_requires_full_update_when_online_listing_is_shorter(self):
        story = {"id": 104, "source_url": "https://example.com/story"}
        self.orchestrator.check_updates.return_value = {"zchapters": [1, 2]}
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = [1, 2, 488]

        result = self.service.check_story_updates(story)

        self.assertEqual(result["pending_chapters"], 0)
        self.assertFalse(result["up_to_date"])
        self.assertTrue(result["requires_full_update"])

    def test_check_story_updates_ignores_shorter_listing_ending_in_announcement(self):
        story = {"id": 117, "source_url": "https://example.com/story"}
        self.orchestrator.check_updates.return_value = {
            "raw": {
                "zchapters": [[number, {"title": f"Chapter {number}"}] for number in range(1, 16)]
                + [[16, {"title": "Book 5 is out on Kindle Unlimited! (+quick update)"}]],
            },
        }
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = list(range(1, 251))
        self.pipeline.chapters_repo.get_by_story.return_value = [
            {"chapter_number": 250, "title": "Chapter 250 - Finale"},
        ]

        result = self.service.check_story_updates(story)

        self.assertTrue(result["up_to_date"])
        self.assertFalse(result["requires_full_update"])
        self.assertEqual(result["pending_chapters"], 0)

    def test_update_story_does_not_download_for_shorter_announcement_listing(self):
        story = {"id": 118, "source_url": "https://example.com/story", "title": "Story"}
        self.orchestrator.check_updates.return_value = {
            "raw": {
                "zchapters": [[number, {"title": f"Chapter {number}"}] for number in range(1, 16)]
                + [[16, {"title": "Book 5 is out on Kindle Unlimited! (+quick update)"}]],
            },
        }
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = list(range(1, 251))
        self.pipeline.chapters_repo.get_by_story.return_value = [
            {"chapter_number": 250, "title": "Chapter 250 - Finale"},
        ]

        result = self.service.update_story(story)

        self.assertTrue(result["up_to_date"])
        self.assertEqual(result["new_chapters"], 0)
        self.orchestrator.download.assert_not_called()

    def test_check_story_updates_compares_remote_and_local_latest_chapter_numbers(self):
        story = {"id": 108, "source_url": "https://example.com/story"}
        self.orchestrator.check_updates.return_value = {
            "chapters": [{"number": number} for number in range(1, 161)],
            "raw": {
                "zchapters": [[160, {"title": "Chapter 1438 - The Fate of a Grand Alliance"}]],
            },
        }
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = list(range(1, 1411))
        self.pipeline.chapters_repo.get_by_story.return_value = [
            {"chapter_number": 1410, "title": "Chapter 1368 - Justified Peak of Hubris"},
        ]

        result = self.service.check_story_updates(story)

        self.assertEqual(result["source_latest_number"], 1438)
        self.assertEqual(result["local_latest_number"], 1368)
        self.assertTrue(result["requires_full_update"])

    def test_check_story_updates_treats_matching_latest_title_as_current(self):
        story = {"id": 109, "source_url": "https://example.com/story"}
        self.orchestrator.check_updates.return_value = {
            "chapters": [{"number": number} for number in range(1, 161)],
            "raw": {
                "zchapters": [
                    [160, {"title": "The Primal Hunter Chapter 1438 - The Fate of a Grand Alliance"}],
                ],
            },
        }
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = list(range(1, 1411))
        self.pipeline.chapters_repo.get_by_story.return_value = [
            {"chapter_number": 1410, "title": "Chapter 1438 - The Fate of a Grand Alliance"},
        ]

        result = self.service.check_story_updates(story)

        self.assertTrue(result["up_to_date"])
        self.assertFalse(result["requires_full_update"])

    def test_update_story_rejects_download_that_does_not_reach_remote_latest_chapter(self):
        story = {"id": 110, "source_url": "https://example.com/story", "title": "Story"}
        self.orchestrator.check_updates.return_value = {
            "chapters": [{"number": number} for number in range(1, 3)],
            "raw": {"zchapters": [[2, {"title": "Chapter 20 - Newest"}]]},
        }
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = list(range(1, 3))
        self.pipeline.chapters_repo.get_by_story.return_value = [
            {"chapter_number": 2, "title": "Chapter 19 - Previous"},
        ]
        self.orchestrator.download.return_value = {
            "url": story["source_url"],
            "title": "Story",
            "file_path": "/downloads/incomplete.epub",
        }
        self.parser.parse.return_value = {
            "title": "Story",
            "chapters": [{"number": number, "title": f"Chapter {number} - old"} for number in range(1, 20)]
            + [{"number": 20, "title": "Chapter 19 - old"}],
        }

        with self.assertRaisesRegex(RuntimeError, "does not contain the source's latest chapter"):
            self.service.update_story(story)

        self.assertEqual(self.pipeline.append_calls, [])

    def test_check_story_updates_returns_pending_chapters(self):
        story = {"id": 200, "source_url": "https://example.com/story"}
        raw = {"zchapters": [1, 2, 3]}

        self.orchestrator.check_updates.return_value = raw
        self.pipeline.chapters_repo.get_chapter_numbers.return_value = [1, 2]

        result = self.service.check_story_updates(story)

        self.assertEqual(result["pending_chapters"], 1)
        self.assertEqual(result["chapter_numbers"], [3])


class TestFanFicFareEngine(unittest.TestCase):
    def test_fetch_chapter_range_uses_isolated_staging_directory(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            download_dir = root / "downloads"
            download_dir.mkdir()
            config_service = MagicMock()
            config_service.write_config.return_value = str(root / "fanficfare.ini")

            engine = FanFicFareEngine(None, config_service, str(download_dir))

            def fake_run(
                url,
                config_path,
                progress_callback=None,
                extra_flags=None,
                input_path=None,
                working_dir=None,
            ):
                return {"title": "Story", "output_filename": "Story.epub"}

            engine._run_fanficfare = MagicMock(side_effect=fake_run)

            result = engine.fetch_chapter_range(
                "https://www.royalroad.com/fiction/123",
                101,
                200,
            )

            call_args = engine._run_fanficfare.call_args
            staging_dir = Path(call_args.kwargs["working_dir"])
            self.assertEqual(call_args.args[0], "https://www.royalroad.com/fiction/123[101-200]")
            self.assertTrue(staging_dir.name.startswith(".fanficfare-range-"))
            self.assertEqual(Path(result["file_path"]), staging_dir / "Story.epub")
            self.assertEqual(result["url"], "https://www.royalroad.com/fiction/123")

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
            self.assertEqual(
                call_kwargs["extra_flags"],
                ["--update-epub", "-o", "always_overwrite=true"],
            )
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
        self.assertEqual(result["story_ids"], [1])
        self.download.update_story.assert_called_once()
        self.notifier.assert_any_call(
            "sync_finished",
            {
                "status": "finished",
                "story_ids": [1],
                "story_title": None,
                "failed_stories": 0,
                "stories_checked": 1,
                "stories_updated": 1,
                "new_chapters": 2,
            },
        )

    def test_check_updates_includes_pending_and_incomplete_stories(self):
        self.stories.get_all_stories.return_value = [
            {"id": 1, "source_url": "https://example.com/1"},
            {"id": 2, "source_url": "https://example.com/2"},
            {"id": 3, "source_url": "https://example.com/3"},
        ]
        self.download.check_story_updates.side_effect = [
            {"story_id": 1, "pending_chapters": 0},
            {"story_id": 2, "pending_chapters": 3},
            {"story_id": 3, "pending_chapters": 0, "requires_full_update": True},
        ]

        result = self.sync_service.check_updates()

        self.assertEqual(result["stories_checked"], 3)
        self.assertEqual(result["stories_with_updates"], 2)
        self.assertEqual(result["pending_chapters"], 3)
        self.assertEqual(result["stories"][0]["story_id"], 2)
        self.assertTrue(result["stories"][1]["requires_full_update"])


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

    async def test_run_auto_check_updates_when_metadata_listing_is_incomplete(self):
        ctx = MagicMock()
        ctx.library_sync = MagicMock()
        ctx.stories = MagicMock()

        ctx.library_sync.auto_sync_enabled.return_value = True
        ctx.stories.get_all_stories.return_value = [
            {"id": 1, "auto_update": True, "source_url": "https://example.com/1"},
        ]
        ctx.library_sync.check_updates.return_value = {
            "pending_chapters": 0,
            "stories": [{"story_id": 1, "requires_full_update": True}],
        }

        await _run_auto_check(ctx)

        ctx.library_sync.update_all.assert_called_once_with([1])
        ctx.library_sync.refresh_covers.assert_not_called()
