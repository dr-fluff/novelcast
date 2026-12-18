import os
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

from novelcast.services.story_download_service import StoryDownloadService


class TestDownloadJobLimit(unittest.TestCase):
    def setUp(self):
        self.settings = MagicMock()
        self.settings.get.return_value.value = 2

        self.service = StoryDownloadService(
            orchestrator=MagicMock(),
            pipeline=MagicMock(),
            parser=MagicMock(),
            stories_repo=MagicMock(),
            settings_service=self.settings,
        )

    def test_never_exceeds_configured_concurrency(self):
        lock = threading.Lock()
        active = 0
        maximum_active = 0
        started = threading.Event()
        release = threading.Event()

        def job():
            nonlocal active, maximum_active

            with self.service._download_job():
                with lock:
                    active += 1
                    maximum_active = max(maximum_active, active)
                    if active == 2:
                        started.set()

                release.wait(timeout=5)

                with lock:
                    active -= 1

        with ThreadPoolExecutor(max_workers=5) as executor:
            futures = [executor.submit(job) for _ in range(5)]

            self.assertTrue(started.wait(timeout=3))
            time.sleep(0.2)

            with lock:
                self.assertEqual(active, 2)

            release.set()

            for future in futures:
                future.result(timeout=5)

        self.assertEqual(maximum_active, 2)
        self.assertEqual(self.service._active_download_jobs, 0)

    def test_slot_is_released_after_exception(self):
        with self.assertRaises(RuntimeError):
            with self.service._download_job():
                raise RuntimeError("test failure")

        self.assertEqual(self.service._active_download_jobs, 0)

    def test_setting_is_read_dynamically(self):
        self.settings.get.return_value.value = 1
        self.assertEqual(self.service._max_concurrent_jobs(), 1)

        self.settings.get.return_value.value = 4
        self.assertEqual(self.service._max_concurrent_jobs(), 4)

    def test_invalid_setting_uses_default(self):
        self.settings.get.return_value.value = "invalid"
        self.assertEqual(self.service._max_concurrent_jobs(), 3)

    def test_add_and_update_share_the_same_limit(self):
        self.settings.get.return_value.value = 1

        first_started = threading.Event()
        release_first = threading.Event()
        second_started = threading.Event()

        def add_story(*args, **kwargs):
            first_started.set()
            release_first.wait(timeout=5)
            return 42

        def update_story(story):
            second_started.set()
            return {"story_id": story["id"]}

        self.service._add_story = add_story
        self.service._update_story = update_story

        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(
                self.service.add_story,
                "https://example.com/story",
            )

            self.assertTrue(first_started.wait(timeout=3))

            second = executor.submit(
                self.service.update_story,
                {"id": 42, "source_url": "https://example.com/story"},
            )

            self.assertFalse(second_started.wait(timeout=0.3))

            release_first.set()

            self.assertEqual(first.result(timeout=3), 42)
            self.assertEqual(
                second.result(timeout=3),
                {"story_id": 42},
            )

        self.assertTrue(second_started.is_set())
        self.assertEqual(self.service._active_download_jobs, 0)

if __name__ == "__main__":
    unittest.main()


