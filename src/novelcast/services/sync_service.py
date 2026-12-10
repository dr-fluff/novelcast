# novelcast/services/sync_service.py

import logging
from datetime import datetime, time, timedelta
from threading import Lock

from novelcast.core import setting_keys

logger = logging.getLogger(__name__)


class LibrarySyncService:
    def __init__(self, stories, download, settings, notifier=None):
        self.stories = stories
        self.download = download
        self.settings = settings
        self.notifier = notifier
        # Assigned by AppContext._init_telegram() after both services exist.
        self.telegram = None
        self._lock = Lock()
        self._last_update_check = {
            "status": "not_checked",
            "stories_checked": 0,
            "stories_with_updates": 0,
            "pending_chapters": 0,
            "stories": [],
        }

    def auto_sync_enabled(self) -> bool:
        value = self.settings.get(setting_keys.LIBRARY_SETTINGS.AUTO_UPDATE, default=True).value
        return value in (True, 1, "1", "true", "True")

    def update_on_startup_enabled(self) -> bool:
        value = self.settings.get(setting_keys.LIBRARY_SETTINGS.UPDATE_ON_STARTUP, default=True).value
        return value in (True, 1, "1", "true", "True")

    def interval_seconds(self) -> int:
        try:
            hours = int(self.settings.get(setting_keys.LIBRARY_SETTINGS.UPDATE_INTERVAL_HOURS, default=24).value)
        except (TypeError, ValueError):
            hours = 24

        return max(1, hours) * 60 * 60

    def next_check_delay_seconds(self) -> int:
        try:
            interval_hours = max(
                1,
                int(self.settings.get(setting_keys.LIBRARY_SETTINGS.UPDATE_INTERVAL_HOURS, default=24).value),
            )
        except (TypeError, ValueError):
            interval_hours = 24

        update_time_raw = self.settings.get(setting_keys.LIBRARY_SETTINGS.UPDATE_TIME, default="02:00").value
        update_time_value = self._parse_update_time(update_time_raw)
        now = datetime.now()
        next_run = datetime.combine(now.date(), update_time_value)

        while next_run <= now:
            next_run += timedelta(hours=interval_hours)

        return max(0, int((next_run - now).total_seconds()))

    def _parse_update_time(self, value: str) -> time:
        if not isinstance(value, str):
            return time(2, 0)

        try:
            hour_str, minute_str = value.split(":", 1)
            hour = int(hour_str)
            minute = int(minute_str)
            return time(hour % 24, minute % 60)
        except Exception:
            return time(2, 0)

    def _filter_stories(self, story_ids=None):
        stories = self.stories.get_all_stories()
        if story_ids is None:
            return stories

        ids = set(story_ids)
        return [story for story in stories if story.get("id") in ids]

    def run_once(self, story_ids=None) -> dict:
        return self.update_all(story_ids)

    def update_all(self, story_ids=None) -> dict:
        if not self._lock.acquire(blocking=False):
            return {
                "status": "already_running",
                "stories_checked": 0,
                "stories_updated": 0,
                "new_chapters": 0,
            }

        try:
            stories = self._filter_stories(story_ids)
            checked = 0
            updated = 0
            new_chapters = 0
            failures: list[dict] = []

            self._emit("sync_run_started", {"stories": len(stories), "story_ids": story_ids})

            for story in stories:
                if not story.get("source_url"):
                    continue

                checked += 1
                title = story.get("title") or f"Story {story.get('id')}"
                self._emit("sync_story_started", {"story_id": story.get("id"), "title": title})

                try:
                    result = self.download.update_story(story)
                except Exception as exc:
                    reason = self._short_reason(exc)

                    logger.error(
                        "Failed to update story id=%s title=%r: %s",
                        story.get("id"),
                        title,
                        reason,
                    )
                    failures.append(
                        {
                            "story_id": story.get("id"),
                            "title": title,
                            "reason": reason,
                        }
                    )
                    self._emit(
                        "sync_story_failed",
                        {"story_id": story.get("id"), "title": title, "error": reason},
                    )
                    continue

                count = int(result.get("new_chapters", 0) or 0)
                if count:
                    updated += 1
                    new_chapters += count
                    self._emit(
                        "sync_story_updated",
                        {
                            "story_id": story.get("id"),
                            "title": title,
                            "new_chapters": count,
                        },
                    )
                else:
                    self._emit(
                        "sync_story_no_changes",
                        {
                            "story_id": story.get("id"),
                            "title": title,
                        },
                    )

            if failures:
                self._notify_failures(failures, checked)

            payload = {
                "status": "finished",
                "story_ids": story_ids,
                "story_title": stories[0].get("title") if len(story_ids or []) == 1 and len(stories) == 1 else None,
                "failed_stories": len(failures),
                "stories_checked": checked,
                "stories_updated": updated,
                "new_chapters": new_chapters,
            }
            if updated == 0:
                self._emit("sync_no_changes", payload)
            self._emit("sync_finished", payload)
            return payload
        finally:
            self._lock.release()

    def check_updates(self, story_ids=None) -> dict:
        if not self._lock.acquire(blocking=False):
            return {**self._last_update_check, "status": "already_running"}

        try:
            stories = self._filter_stories(story_ids)
            checked = 0
            pending_chapters = 0
            pending_stories = []

            self._emit("sync_check_started", {"stories": len(stories), "story_ids": story_ids})

            for story in stories:
                if not story.get("source_url"):
                    continue

                checked += 1
                try:
                    result = self.download.check_story_updates(story)
                except Exception as exc:
                    logger.error(
                        "Failed to check story id=%s title=%r: %s",
                        story.get("id"),
                        story.get("title"),
                        self._short_reason(exc),
                    )
                    continue

                count = int(result.get("pending_chapters", 0) or 0)
                if not count and not result.get("requires_full_update"):
                    continue

                pending_chapters += count
                pending_stories.append(result)

            self._last_update_check = {
                "status": "finished",
                "stories_checked": checked,
                "stories_with_updates": len(pending_stories),
                "pending_chapters": pending_chapters,
                "stories": pending_stories,
            }

            self._emit("sync_check_finished", self._last_update_check)
            return self._last_update_check
        finally:
            self._lock.release()

    def refresh_covers(self, story_ids=None) -> int:
        """Refresh source covers after a no-chapter-change sync pass."""
        refreshed = 0
        for story in self._filter_stories(story_ids):
            if not story.get("source_url"):
                continue
            try:
                refreshed += int(bool(self.download.refresh_cover(story)))
            except Exception:
                logger.warning("Failed to refresh cover for story id=%s", story.get("id"), exc_info=True)
        return refreshed

    def pending_count(self) -> int:
        return int(self._last_update_check.get("stories_with_updates", 0) or 0)

    def pending_chapter_count(self) -> int:
        return int(self._last_update_check.get("pending_chapters", 0) or 0)

    def last_update_check(self) -> dict:
        return dict(self._last_update_check)

    @staticmethod
    def _short_reason(exc: Exception) -> str:
        """Return a concise, user-friendly exception message."""
        message = str(exc).strip()

        if not message:
            message = type(exc).__name__

        # Keep only the final line if the exception contains multiline output.
        lines = [line.strip() for line in message.splitlines() if line.strip()]
        reason = lines[-1] if lines else type(exc).__name__

        return reason[:200]

    def _notify_failures(self, failures: list[dict], checked: int):
        telegram = getattr(self, "telegram", None)
        if not telegram:
            return
        try:
            # TelegramService.send_message() checks enabled/token/chat_id itself.
            telegram.notify_update_failures(failures, checked)
        except Exception:
            logger.exception("Failed to send telegram failure notification")

    def _emit(self, event_type: str, payload: dict):
        if self.notifier:
            self.notifier(event_type, payload)
