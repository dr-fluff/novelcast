import unittest

from novelcast.api.ws.notifications import ConnectionManager


class TestConnectionManager(unittest.IsolatedAsyncioTestCase):
    async def test_active_job_replay_keeps_label_with_latest_progress(self):
        manager = ConnectionManager()
        await manager._job_start("download-test", "job:start", {"label": "Adding 'Example'", "status": "running"})

        await manager._job_update(
            "download-test",
            "job:progress",
            {"status": "running", "message": "Downloading chapters…"},
        )

        replay = manager._active_jobs["download-test"]
        self.assertEqual(replay["type"], "job:progress")
        self.assertEqual(replay["payload"]["label"], "Adding 'Example'")
        self.assertEqual(replay["payload"]["message"], "Downloading chapters…")
