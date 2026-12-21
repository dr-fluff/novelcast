# novelcast/services/story_download_service.py

import asyncio
import inspect
import logging
import re
import shutil
import uuid
import threading
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx

from novelcast.core import setting_keys
from novelcast.utils.chapter_labels import extract_chapter_label
from novelcast.utils.html import clean_html_description
from novelcast.utils.url import normalize_story_url

from . import story_download_errors as errors
from . import story_download_keys as keys

logger = logging.getLogger(__name__)

_PATREON_SETTING_KEYS = (
    keys.KEY_CHAPTER_REGEX,
    keys.KEY_CONTENT_SOURCE,
    keys.KEY_FILENAME_PATTERN,
)
_FFF_RANGE_EPUB_STALE_SETTING = "computed.fanficfare_range_epub_stale"


class StoryDownloadService:
    def __init__(
        self,
        orchestrator,
        pipeline,
        parser,
        stories_repo,
        settings_service,
        notifier=None,
        chapter_filter=None,
    ):
        self.orchestrator = orchestrator
        self.pipeline = pipeline
        self.parser = parser
        self.stories_repo = stories_repo
        self.notifier = notifier
        self.settings_service = settings_service
        self.chapter_filter = chapter_filter
        self._job_condition = threading.Condition()
        self._active_download_jobs = 0

    def _max_concurrent_jobs(self) -> int:
        try:
            setting = self.settings_service.get(
                setting_keys.APP_SETTINGS.MAX_CONCURRENT_JOBS
            )
            value = int(getattr(setting, "value", 3))
        except (AttributeError, TypeError, ValueError, OverflowError):
            value = 3

        return max(1, min(value, 10))

    @contextmanager
    def _download_job(self):
        with self._job_condition:
            while self._active_download_jobs >= self._max_concurrent_jobs():
                self._job_condition.wait(timeout=0.5)

            self._active_download_jobs += 1

        try:
            yield
        finally:
            with self._job_condition:
                self._active_download_jobs -= 1
                self._job_condition.notify_all()

    def _download_raw(
        self,
        url: str,
        progress_callback=None,
        story_match: str | None = None,
    ) -> dict:
        return self.orchestrator.download(
            url,
            progress_callback=progress_callback,
            story_match=story_match,
        )

    def _parse_raw(self, raw: dict, settings: dict | None = None) -> dict:
        if settings and keys.KEY_SETTINGS in inspect.signature(self.parser.parse).parameters:
            parsed = self.parser.parse(raw, settings=settings)
        else:
            parsed = self.parser.parse(raw)
        parsed[keys.KEY_SOURCE_URL] = raw.get(keys.KEY_URL) or raw.get(keys.KEY_SOURCE_URL)
        parsed[keys.KEY_SOURCE_FILE_PATH] = raw.get(keys.KEY_FILE_PATH)
        return parsed

    def _load_patreon_settings(self, story_id: int) -> dict:
        settings = {}
        for key in _PATREON_SETTING_KEYS:
            value = self.stories_repo.get_story_setting(story_id, f"patreon.{key}")
            if value is not None:
                settings[key] = value
        return settings

    def _save_patreon_settings(
        self,
        story_id: int,
        chapter_regex: str | None = None,
        content_source: str | None = None,
        filename_pattern: str | None = None,
    ) -> None:
        if chapter_regex:
            self.stories_repo.set_story_setting(story_id, f"patreon.{keys.KEY_CHAPTER_REGEX}", chapter_regex)
        if content_source:
            self.stories_repo.set_story_setting(story_id, f"patreon.{keys.KEY_CONTENT_SOURCE}", content_source)
        if filename_pattern:
            self.stories_repo.set_story_setting(story_id, f"patreon.{keys.KEY_FILENAME_PATTERN}", filename_pattern)

    def _filter_chapters(self, parsed: dict, selected_chapters: list[int]) -> dict:
        if not selected_chapters:
            return parsed

        selected_set = set(selected_chapters)
        original_chapters = parsed.get(keys.KEY_CHAPTERS, [])
        filtered = [ch for ch in original_chapters if ch.get(keys.KEY_NUMBER) in selected_set]
        logger.debug("Filtered chapters from %d to %d", len(original_chapters), len(filtered))
        parsed[keys.KEY_CHAPTERS] = filtered
        return parsed

    def add_story(
        self,
        url: str,
        selected_chapters: list[int] | None = None,
        story_match: str | None = None,
        content_source: str | None = None,
        filename_pattern: str | None = None,
        download_id: str | None = None,
    ):
        with self._download_job():
            return self._add_story(
                url=url,
                selected_chapters=selected_chapters,
                story_match=story_match,
                content_source=content_source,
                filename_pattern=filename_pattern,
                download_id=download_id,
            )

    def _add_story(
        self,
        url: str,
        selected_chapters: list[int] | None = None,
        story_match: str | None = None,
        content_source: str | None = None,
        filename_pattern: str | None = None,
        download_id: str | None = None,
    ):
        logger.debug("Story download requested of URL: %s", url)
        if selected_chapters:
            logger.debug("Filtering to selected chapters: %s", selected_chapters)
        if story_match:
            logger.debug("Filtering by regex: %s", story_match)

        normalized_url = normalize_story_url(url)
        download_id = download_id or str(uuid.uuid4())
        self._emit(
            "download_started",
            {keys.KEY_DOWNLOAD_ID: download_id, keys.KEY_SOURCE_URL: normalized_url},
        )

        try:
            existing = self.stories_repo.get_by_url(normalized_url)
            if existing:
                self._emit(
                    "download_finished",
                    {
                        keys.KEY_DOWNLOAD_ID: download_id,
                        keys.KEY_STORY_ID: existing[keys.KEY_ID],
                        keys.KEY_TITLE: existing.get(keys.KEY_TITLE),
                    },
                )
                return existing[keys.KEY_ID]

            def progress(message: str, progress_value: int | None = None):
                self._emit(
                    "download_progress",
                    {
                        keys.KEY_DOWNLOAD_ID: download_id,
                        keys.KEY_SOURCE_URL: normalized_url,
                        keys.KEY_PROGRESS: progress_value,
                        keys.KEY_INDETERMINATE: progress_value is None,
                    },
                )

            raw = self._download_raw(normalized_url, progress_callback=progress, story_match=story_match)
            source_url = raw.get(keys.KEY_URL) or normalized_url

            story_id = self.stories_repo.create(
                raw.get(keys.KEY_TITLE) or "Unknown",
                raw.get(keys.KEY_AUTHOR),
                source_url,
            )

            # Persist Patreon-specific per-story settings now that story_id exists.
            request_settings = {}
            if story_match:
                request_settings[keys.KEY_CHAPTER_REGEX] = story_match
            if content_source:
                request_settings[keys.KEY_CONTENT_SOURCE] = content_source
            if filename_pattern:
                request_settings[keys.KEY_FILENAME_PATTERN] = filename_pattern

            if request_settings:
                self._save_patreon_settings(
                    story_id,
                    chapter_regex=request_settings.get(keys.KEY_CHAPTER_REGEX),
                    content_source=request_settings.get(keys.KEY_CONTENT_SOURCE),
                    filename_pattern=request_settings.get(keys.KEY_FILENAME_PATTERN),
                )

            parsed = self._parse_raw(raw, settings=request_settings)

            if selected_chapters:
                parsed = self._filter_chapters(parsed, selected_chapters)

            self._update_story_metadata(story_id, raw, parsed)

            author_name = parsed.get(keys.KEY_AUTHOR) or raw.get(keys.KEY_AUTHOR)
            if author_name:
                from novelcast.db.repositories.author_repository import AuthorRepository

                author_repo = AuthorRepository(self.stories_repo._session_factory)
                author_id = author_repo.get_or_create(author_name)
                author_repo.link_to_story(author_id, story_id)

            self.pipeline.persist(story_id, parsed)

            telegram = getattr(self, "telegram", None)
            if telegram and self.settings_service.get(setting_keys.TELEGRAM_SETTINGS.ENABLED).value:
                try:
                    telegram.notify_story_added(
                        title=parsed.get(keys.KEY_TITLE) or raw.get(keys.KEY_TITLE) or "Unknown",
                        author=parsed.get(keys.KEY_AUTHOR) or raw.get(keys.KEY_AUTHOR),
                        link=parsed.get(keys.KEY_SOURCE_URL) or raw.get(keys.KEY_URL) or normalized_url,
                    )
                except Exception:
                    logger.exception("Failed to send telegram notification")

            check = self.pipeline.integrity_check(story_id)
            if not check[keys.KEY_OK]:
                self._handle_integrity_failure(story_id, normalized_url, check, download_id)

            self._emit(
                "download_finished",
                {
                    keys.KEY_DOWNLOAD_ID: download_id,
                    keys.KEY_STORY_ID: story_id,
                    keys.KEY_TITLE: parsed.get(keys.KEY_TITLE),
                },
            )

            return story_id
        except Exception as e:
            self._emit(
                "download_failed",
                {
                    keys.KEY_DOWNLOAD_ID: download_id,
                    keys.KEY_SOURCE_URL: normalized_url,
                    keys.KEY_ERROR: str(e),
                },
            )
            raise

    def _chapter_update_batch_ranges(
        self,
        story_id: int,
        source_url: str,
        update_check: dict,
    ) -> list[tuple[int, int]] | None:
        """Plan which chapter ranges to fetch for an update.

        Only the chapter numbers missing from the database are requested.  The
        local EPUB, and anything else on disk, plays no part in this decision.
        Consecutive missing numbers are grouped into runs and each run is split
        into batches of at most the configured batch size.  Returns None when
        the engine cannot download ranges or there is nothing to plan from, in
        which case the caller falls back to a fresh full download.
        """
        if not update_check:
            return None

        supports_ranges = getattr(self.orchestrator, "supports_chapter_ranges", None)
        if not callable(supports_ranges) or supports_ranges(source_url) is not True:
            return None

        pending = sorted(set(update_check.get(keys.KEY_CHAPTER_NUMBERS) or []))
        if not pending:
            return None

        if not self._numbers_align_with_source(story_id, update_check, pending):
            return None

        return self._ranges_from_numbers(pending, self._chapter_batch_size())

    def _numbers_align_with_source(self, story_id: int, update_check: dict, pending: list[int]) -> bool:
        """True only when database chapter numbers are known to equal source positions.

        Library numbering can drift from the source's (old chapters removed by
        the author, label-based numbering, merged duplicates).  Treating such
        numbers as source positions would re-download chapters that are already
        stored, so the plan is trusted only when the library is exactly
        1..N, the missing chapters are exactly N+1..online, and the source's
        chapter at position N has the same title as the library's chapter N.
        """
        local_numbers = sorted(self.pipeline.chapters_repo.get_chapter_numbers(story_id) or [])
        if not local_numbers:
            return False

        local_latest = local_numbers[-1]
        online_latest = int(update_check.get(keys.KEY_ONLINE_CHAPTERS) or 0)
        if local_numbers != list(range(1, local_latest + 1)):
            return False
        if pending != list(range(local_latest + 1, online_latest + 1)):
            return False

        listing = update_check.get(keys.KEY_SOURCE_CHAPTERS) or []
        if len(listing) >= local_latest:
            local_chapter = next(
                (
                    chapter
                    for chapter in self.pipeline.chapters_repo.get_by_story(story_id)
                    if chapter.get(keys.KEY_CHAPTER_NUMBER) == local_latest
                ),
                None,
            )
            local_key = self._chapter_title_key((local_chapter or {}).get(keys.KEY_TITLE))
            source_key = self._chapter_title_key(listing[local_latest - 1].get(keys.KEY_TITLE))
            if local_key and source_key and local_key != source_key:
                logger.info(
                    "Library numbering does not line up with the source listing: story=%s position=%s",
                    story_id,
                    local_latest,
                )
                return False

        return True

    @staticmethod
    def _chapter_title_key(title: str | None) -> str:
        return re.sub(r"[\W_]+", " ", title or "").strip().casefold()

    def _chapters_after_last_known_title(
        self,
        listing: list[dict],
        local_chapters: list[dict],
        local_latest: int,
    ) -> list[dict] | None:
        """Everything in the source listing after the last chapter the library already has.

        Chapters are matched by their full normalized title, so differences in
        database numbering do not matter.  New chapters are numbered after the
        library's latest chapter.  Returns None unless the match is convincing:
        at least three known chapters, with the listing up to the last known one
        being almost entirely known.
        """
        local_keys = {self._chapter_title_key(chapter.get(keys.KEY_TITLE)) for chapter in local_chapters}
        local_keys.discard("")

        known = [
            index
            for index, chapter in enumerate(listing)
            if self._chapter_title_key(chapter.get(keys.KEY_TITLE)) in local_keys
        ]
        if len(known) < 3:
            return None

        last_known = known[-1]
        if len(known) < 0.8 * (last_known + 1):
            return None

        return [
            {**chapter, keys.KEY_NUMBER: local_latest + offset}
            for offset, chapter in enumerate(listing[last_known + 1 :], start=1)
        ]

    def _align_range_chapters(
        self,
        chapters: list[dict],
        listing: list[dict],
        start: int,
        end: int,
    ) -> list[dict] | None:
        """Drop extra items from a ranged EPUB by matching it to the source titles.

        A ranged FanFicFare EPUB can carry items besides the requested chapters,
        such as a title page whose title ("Story (Ch 74-77)") happens to match a
        chapter pattern.  The source listing says which titles the range should
        contain, so extras are dropped only when every expected title is found,
        in order.  Returns None when the EPUB cannot be aligned that way.
        """
        if len(listing) < end:
            return None

        expected = [
            self._chapter_title_key(listing[position - 1].get(keys.KEY_TITLE)) for position in range(start, end + 1)
        ]
        if not all(expected):
            return None

        matched: list[dict] = []
        dropped: list[str | None] = []
        for chapter in chapters:
            next_expected = expected[len(matched)] if len(matched) < len(expected) else None
            if next_expected and self._chapter_title_key(chapter.get(keys.KEY_TITLE)) == next_expected:
                matched.append(chapter)
            else:
                dropped.append(chapter.get(keys.KEY_TITLE))

        if len(matched) != len(expected):
            return None

        logger.warning(
            "Dropped %d extra item(s) from the ranged EPUB for chapters %s-%s: %s",
            len(dropped),
            start,
            end,
            dropped,
        )
        return matched

    def _align_patreon_numbering(self, story_id: int, raw: dict, parsed: dict) -> None:
        """Make a Patreon download line up with the chapters already stored.

        Chapters are matched by number when they are saved, so a download whose
        numbering differs from the library (the parser's ordering changed, the
        chapter title filter was edited, a post was removed) would overwrite the
        wrong chapters.  Chapters are matched by title instead, and a stored
        chapter's title and files are never changed here.

        - When every stored chapter is in the download and its title is unique,
          only the numbers move, so the library follows the title-number order
          (ids, files and reading progress stay).
        - Otherwise (a narrower filter, a removed post, duplicate titles) the
          stored chapters keep their numbers exactly as they are, the download
          is renumbered to match them, and only posts that are not stored yet
          are added, after the latest chapter.
        """
        if raw.get(keys.KEY_FORMAT) != keys.FORMAT_PATREON:
            return

        parsed_chapters = parsed.get(keys.KEY_CHAPTERS) or []
        local_chapters = self.pipeline.chapters_repo.get_by_story(story_id)
        if not parsed_chapters or not local_chapters:
            return

        moves = self._patreon_renumbering_moves(local_chapters, parsed_chapters)
        if moves is None:
            self._number_download_after_stored_chapters(story_id, local_chapters, parsed_chapters)
            return

        if moves:
            self.pipeline.chapters_repo.renumber(story_id, moves)
            logger.info("Renumbered %d Patreon chapters to match their post titles: story=%s", len(moves), story_id)

    def _patreon_renumbering_moves(
        self,
        local_chapters: list[dict],
        parsed_chapters: list[dict],
    ) -> dict[int, int] | None:
        """Chapter id -> new number, or None when renumbering the library is not safe."""
        parsed_numbers: dict[str, list[int]] = {}
        for chapter in parsed_chapters:
            title_key = self._chapter_title_key(chapter.get(keys.KEY_TITLE))
            parsed_numbers.setdefault(title_key, []).append(chapter[keys.KEY_NUMBER])

        local_title_counts: dict[str, int] = {}
        for chapter in local_chapters:
            title_key = self._chapter_title_key(chapter.get(keys.KEY_TITLE))
            local_title_counts[title_key] = local_title_counts.get(title_key, 0) + 1

        moves: dict[int, int] = {}
        for chapter in local_chapters:
            title_key = self._chapter_title_key(chapter.get(keys.KEY_TITLE))
            targets = parsed_numbers.get(title_key, [])
            if not title_key or not targets:
                return None  # a stored chapter is not in the download: leave the library alone
            if local_title_counts[title_key] != 1 or len(targets) != 1:
                return None
            if targets[0] != chapter[keys.KEY_CHAPTER_NUMBER]:
                moves[chapter[keys.KEY_ID]] = targets[0]

        final_numbers = [
            moves.get(chapter[keys.KEY_ID], chapter[keys.KEY_CHAPTER_NUMBER]) for chapter in local_chapters
        ]
        if len(set(final_numbers)) != len(final_numbers):
            return None
        return moves

    def _number_download_after_stored_chapters(
        self,
        story_id: int,
        local_chapters: list[dict],
        parsed_chapters: list[dict],
    ) -> None:
        """Give each downloaded post its stored number, and new posts numbers after the latest chapter."""
        stored_numbers: dict[str, list[int]] = {}
        for chapter in sorted(local_chapters, key=lambda item: item[keys.KEY_CHAPTER_NUMBER]):
            title_key = self._chapter_title_key(chapter.get(keys.KEY_TITLE))
            stored_numbers.setdefault(title_key, []).append(chapter[keys.KEY_CHAPTER_NUMBER])

        next_number = max(chapter[keys.KEY_CHAPTER_NUMBER] for chapter in local_chapters) + 1
        added = 0
        for chapter in parsed_chapters:
            title_key = self._chapter_title_key(chapter.get(keys.KEY_TITLE))
            if stored_numbers.get(title_key):
                chapter[keys.KEY_NUMBER] = stored_numbers[title_key].pop(0)
            else:
                chapter[keys.KEY_NUMBER] = next_number
                next_number += 1
                added += 1

        logger.info(
            "Stored Patreon chapters left unchanged; %d new post(s) numbered after the latest chapter: story=%s",
            added,
            story_id,
        )

    def _chapter_batch_size(self) -> int:
        batch_setting = self.settings_service.get(setting_keys.DOWNLOADS_SETTINGS.CHAPTER_BATCH_SIZE)
        batch_size = int(getattr(batch_setting, "value", 100))
        if batch_size < 1:
            raise ValueError(f"FanFicFare chapter batch size must be positive, got {batch_size}")
        return batch_size

    @staticmethod
    def _ranges_from_numbers(numbers: list[int], batch_size: int) -> list[tuple[int, int]]:
        """Group consecutive numbers into runs and split each run into batches."""
        ranges: list[tuple[int, int]] = []
        run_start = previous = numbers[0]
        for number in numbers[1:] + [None]:
            if number is not None and number == previous + 1:
                previous = number
                continue
            ranges.extend(
                (batch_start, min(batch_start + batch_size - 1, previous))
                for batch_start in range(run_start, previous + 1, batch_size)
            )
            if number is not None:
                run_start = previous = number
        return ranges

    def _plan_title_reconciled_ranges(
        self,
        story_id: int,
        source_url: str,
        update_check: dict,
    ) -> tuple[list[tuple[int, int]], dict[int, int]] | None:
        """Plan a range download when the source listing no longer lines up by number.

        This covers authors who remove or reshuffle old chapters.  The source
        listing is matched against the chapters already in the database by
        title and chapter label, and only source positions that are newer than
        the library are requested.  Returns (ranges, source position -> database
        number), with empty ranges when nothing is new, or None when the
        listing cannot be aligned safely (the caller then downloads in full).
        """
        supports_ranges = getattr(self.orchestrator, "supports_chapter_ranges", None)
        if not callable(supports_ranges) or supports_ranges(source_url) is not True:
            return None

        listing = update_check.get(keys.KEY_SOURCE_CHAPTERS) or []
        local_chapters = self.pipeline.chapters_repo.get_by_story(story_id)
        if not listing or not local_chapters:
            return None

        local_latest = max((chapter.get(keys.KEY_CHAPTER_NUMBER) or 0 for chapter in local_chapters), default=0)
        reconciled = self._reconcile_newer_source_chapters(
            [dict(chapter) for chapter in listing],
            local_chapters,
            local_latest,
        )
        if reconciled is None:
            reconciled = self._chapters_after_last_known_title(listing, local_chapters, local_latest)
        if reconciled is None:
            logger.info(
                "Could not tell which source chapters the library already has: story=%s source=%s local=%s",
                story_id,
                len(listing),
                len(local_chapters),
            )
            return None

        number_map = {chapter[keys.KEY_SOURCE_POSITION]: chapter[keys.KEY_NUMBER] for chapter in reconciled}
        if not number_map:
            return [], {}

        ranges = self._ranges_from_numbers(sorted(number_map), self._chapter_batch_size())
        logger.info(
            "Downloading only chapters missing from the library after title reconciliation: story=%s ranges=%s",
            story_id,
            ranges,
        )
        return ranges, number_map

    def _download_chapter_batches(
        self,
        story_id: int,
        source_url: str,
        batch_ranges: list[tuple[int, int]],
        settings: dict,
        initial_parsed: dict,
        update_check: dict,
        progress_callback=None,
        number_map: dict[int, int] | None = None,
    ) -> tuple[list[int], dict]:
        new_chapters = []
        last_parsed = initial_parsed
        expected_latest_number = update_check.get(keys.KEY_SOURCE_LATEST_NUMBER)

        batch_count = len(batch_ranges)
        for batch_index, (start, end) in enumerate(batch_ranges, start=1):
            logger.info(
                "Downloading FanFicFare chapter batch %d/%d: story=%s chapters=%s-%s",
                batch_index,
                len(batch_ranges),
                story_id,
                start,
                end,
            )

            def batch_progress(
                message: str,
                progress_value: int | None = None,
                batch_index: int = batch_index,
            ):
                if progress_callback:
                    batch_progress_value = (
                        None
                        if progress_value is None
                        else round(((batch_index - 1) + min(max(progress_value, 0), 100) / 100) / batch_count * 100)
                    )
                    progress_callback(message, batch_progress_value)

            raw = self.orchestrator.download_chapter_range(
                source_url,
                start,
                end,
                progress_callback=batch_progress,
            )
            staged_epub = raw.get(keys.KEY_FILE_PATH)
            try:
                parsed = self._parse_raw(raw, settings=settings)
                chapters = parsed.get(keys.KEY_CHAPTERS, [])
                if len(chapters) != end - start + 1:
                    aligned = self._align_range_chapters(
                        chapters,
                        update_check.get(keys.KEY_SOURCE_CHAPTERS) or [],
                        start,
                        end,
                    )
                    if aligned is None:
                        raise RuntimeError(errors.chapter_batch_count_mismatch(start, end, len(chapters)))
                    chapters = aligned
                    parsed[keys.KEY_CHAPTERS] = chapters

                if end == batch_ranges[-1][1]:
                    downloaded_latest_title = max(
                        chapters,
                        key=lambda chapter: chapter.get(keys.KEY_NUMBER) or 0,
                    ).get(keys.KEY_TITLE)
                    downloaded_latest_number = self._chapter_number(downloaded_latest_title)
                    if (
                        expected_latest_number is not None
                        and downloaded_latest_number is not None
                        and downloaded_latest_number < expected_latest_number
                    ):
                        raise RuntimeError(
                            errors.downloaded_epub_missing_latest_chapter(
                                downloaded_latest_number,
                                expected_latest_number,
                            )
                        )

                # A range download numbers its chapters from 1; map them back to
                # their position in the source listing.
                # With a number map (title-reconciled updates) the database number
                # comes from the map instead of the source position.
                for offset, chapter in enumerate(chapters):
                    position = start + offset
                    chapter[keys.KEY_NUMBER] = number_map[position] if number_map else position

                parsed[keys.KEY_SOURCE_URL] = source_url
                parsed[keys.KEY_SOURCE_FILE_PATH] = None
                self.stories_repo.set_story_setting(
                    story_id,
                    _FFF_RANGE_EPUB_STALE_SETTING,
                    "1",
                    category="computed",
                    type="bool",
                )
                added = self.pipeline.append_new_chapters(story_id, parsed)
                new_chapters.extend(added)
                parsed[keys.KEY_CHAPTERS] = chapters
                last_parsed = parsed
                logger.info(
                    "Saved FanFicFare chapter batch %d/%d: story=%s chapters_added=%d",
                    batch_index,
                    len(batch_ranges),
                    story_id,
                    len(added),
                )
            finally:
                self._cleanup_update_staging(staged_epub, story_id)

        return sorted(set(new_chapters)), last_parsed

    def update_story(self, story: dict) -> dict:
        with self._download_job():
            return self._update_story(story)

    def _up_to_date_result(self, story_id: int, source_url: str, title: str | None, update_check: dict) -> dict:
        integrity = self.pipeline.integrity_check(story_id)
        if not integrity[keys.KEY_OK]:
            self._handle_integrity_failure(story_id, source_url, integrity, download_id=None)

        logger.info(
            "Story has no pending chapters: story=%s online=%s local=%s",
            story_id,
            update_check.get(keys.KEY_ONLINE_CHAPTERS),
            update_check.get(keys.KEY_LOCAL_CHAPTERS),
        )
        self._emit(
            "update_finished",
            {keys.KEY_STORY_ID: story_id, keys.KEY_TITLE: title, keys.KEY_NEW_CHAPTERS: 0},
        )
        return {
            keys.KEY_STORY_ID: story_id,
            keys.KEY_NEW_CHAPTERS: 0,
            keys.KEY_CHAPTER_NUMBERS: [],
            keys.KEY_UP_TO_DATE: True,
        }

    def _update_story(self, story: dict) -> dict:
        story_id = story.get(keys.KEY_ID)
        source_url = story.get(keys.KEY_SOURCE_URL)
        title = story.get(keys.KEY_TITLE)
        if not story_id or not source_url:
            return {keys.KEY_STORY_ID: story_id, keys.KEY_NEW_CHAPTERS: 0, keys.KEY_SKIPPED: True}

        logger.info(
            "Updating story",
            extra={keys.KEY_STORY_NAME: title, keys.KEY_STORY_ID: story_id, keys.KEY_SOURCE_URL: source_url},
        )
        self._emit(
            "update_story_started",
            {
                keys.KEY_STORY_ID: story_id,
                keys.KEY_TITLE: title,
                keys.KEY_SOURCE_URL: source_url,
            },
        )

        requires_full_update = False
        update_check = {}
        try:
            update_check = self.check_story_updates(story)
        except Exception:
            logger.warning(
                "Metadata-only update check failed; falling back to full download for story=%s",
                story_id,
                exc_info=True,
            )
        else:
            # Royal Road can replace a cover independently of publishing a
            # chapter.  Check it on every requested story update, including
            # otherwise up-to-date stories.
            self.refresh_cover(story)
            requires_full_update = bool(update_check.get(keys.KEY_REQUIRES_FULL_UPDATE))
            if update_check.get(keys.KEY_UP_TO_DATE):
                return self._up_to_date_result(story_id, source_url, title, update_check)

        settings = self._load_patreon_settings(story_id)

        def progress(message: str, progress_value: int | None = None):
            self._emit(
                "update_download_progress",
                {
                    keys.KEY_STORY_ID: story_id,
                    keys.KEY_TITLE: title,
                    keys.KEY_MESSAGE: message,
                    keys.KEY_PROGRESS: progress_value,
                    keys.KEY_INDETERMINATE: progress_value is None,
                },
            )

        if requires_full_update:
            logger.info(
                "The source listing requires additional chapter verification: story=%s",
                story_id,
            )

        number_map = None
        batch_ranges = self._chapter_update_batch_ranges(story_id, source_url, update_check)
        if not batch_ranges and update_check:
            plan = self._plan_title_reconciled_ranges(story_id, source_url, update_check)
            if plan is not None:
                batch_ranges, number_map = plan
                if not batch_ranges:
                    return self._up_to_date_result(story_id, source_url, title, update_check)
        if batch_ranges:
            parsed = {
                keys.KEY_TITLE: update_check.get(keys.KEY_TITLE) or title,
                keys.KEY_AUTHOR: update_check.get(keys.KEY_AUTHOR),
                keys.KEY_SOURCE_URL: source_url,
                keys.KEY_CHAPTERS: [],
                keys.KEY_SOURCE_FILE_PATH: None,
            }
            self._update_story_metadata(story_id, update_check, parsed)
            new_chapters, parsed = self._download_chapter_batches(
                story_id,
                source_url,
                batch_ranges,
                settings,
                parsed,
                update_check,
                progress_callback=progress,
                number_map=number_map,
            )
            check = self.pipeline.integrity_check(story_id)
            if not check[keys.KEY_OK]:
                self._handle_integrity_failure(story_id, source_url, check, download_id=None)
        else:
            raw = self._download_raw(
                source_url,
                progress_callback=progress,
                story_match=settings.get(keys.KEY_CHAPTER_REGEX),
            )
            staged_epub = raw.get(keys.KEY_FILE_PATH)
            try:
                parsed = self._parse_raw(raw, settings=settings)
                self._align_patreon_numbering(story_id, raw, parsed)
                if requires_full_update:
                    local_numbers = self.pipeline.chapters_repo.get_chapter_numbers(story_id)
                    parsed_numbers = [chapter[keys.KEY_NUMBER] for chapter in parsed.get(keys.KEY_CHAPTERS, [])]
                    local_latest = max(local_numbers, default=0)
                    parsed_count = max(parsed_numbers, default=0)
                    expected_latest_number = update_check.get(keys.KEY_SOURCE_LATEST_NUMBER)
                    downloaded_latest_title = max(
                        parsed.get(keys.KEY_CHAPTERS, []),
                        key=lambda chapter: chapter.get(keys.KEY_NUMBER) or 0,
                        default={},
                    ).get(keys.KEY_TITLE)
                    downloaded_latest_number = self._chapter_number(downloaded_latest_title)
                    if (
                        expected_latest_number is not None
                        and downloaded_latest_number is not None
                        and downloaded_latest_number < expected_latest_number
                    ):
                        logger.error(
                            "Discarding download that does not reach the source's latest chapter: "
                            "story=%s source_latest=%s downloaded_latest=%s",
                            story_id,
                            expected_latest_number,
                            downloaded_latest_number,
                        )
                        raise RuntimeError(
                            errors.downloaded_epub_missing_latest_chapter(
                                downloaded_latest_number,
                                expected_latest_number,
                            )
                        )

                    if parsed_count < local_latest:
                        local_chapters = self.pipeline.chapters_repo.get_by_story(story_id)
                        reconciled = self._reconcile_newer_source_chapters(
                            parsed.get(keys.KEY_CHAPTERS, []),
                            local_chapters,
                            local_latest,
                        )
                        if reconciled is None:
                            logger.error(
                                "Could not safely reconcile a shorter EPUB: story=%s "
                                "database_latest=%s parsed_count=%s source_latest=%s",
                                story_id,
                                local_latest,
                                parsed_count,
                                expected_latest_number,
                            )
                            raise RuntimeError(errors.shorter_epub_could_not_be_aligned())

                        parsed[keys.KEY_CHAPTERS] = reconciled
                        # A partial EPUB must not replace the library's existing EPUB.
                        parsed[keys.KEY_SOURCE_FILE_PATH] = None
                        if reconciled:
                            logger.warning(
                                "Appending title-verified chapters from a shorter EPUB without replacing "
                                "the stored EPUB: story=%s new_chapters=%s source_latest=%s",
                                story_id,
                                len(reconciled),
                                expected_latest_number,
                            )
                        else:
                            logger.info(
                                "Shorter EPUB safely aligned but contains no chapters newer than the "
                                "library: story=%s database_latest=%s parsed_count=%s",
                                story_id,
                                local_latest,
                                parsed_count,
                            )

                self._update_story_metadata(story_id, raw, parsed)

                new_chapters = self.pipeline.append_new_chapters(story_id, parsed)
                if parsed.get(keys.KEY_SOURCE_FILE_PATH):
                    self.stories_repo.set_story_setting(
                        story_id,
                        _FFF_RANGE_EPUB_STALE_SETTING,
                        "0",
                        category="computed",
                        type="bool",
                    )

                check = self.pipeline.integrity_check(story_id)
                if not check[keys.KEY_OK]:
                    self._handle_integrity_failure(story_id, source_url, check, download_id=None)
            finally:
                self._cleanup_update_staging(staged_epub, story_id)

        final_title = parsed.get(keys.KEY_TITLE) or title

        def update_payload():
            return {
                keys.KEY_STORY_ID: story_id,
                keys.KEY_TITLE: final_title,
                keys.KEY_NEW_CHAPTERS: len(new_chapters),
            }

        if new_chapters:
            self._emit(
                "update_progress",
                update_payload(),
            )
            self._emit(
                "sync_story_updated",
                update_payload(),
            )

            telegram = getattr(self, "telegram", None)
            if (
                telegram
                and story.get(keys.KEY_TELEGRAM_NOTIFICATIONS, True)
                and self.settings_service.get(setting_keys.TELEGRAM_SETTINGS.ENABLED).value
            ):
                logger.info("telegram msg notify_story_updated")
                try:
                    telegram.notify_story_updated(
                        title=final_title,
                        author=parsed.get(keys.KEY_AUTHOR),
                        link=source_url,
                        new_chapters=len(new_chapters),
                    )
                except Exception:
                    logger.exception("Failed to send telegram notification")

        self._emit(
            "update_finished",
            update_payload(),
        )

        return update_payload() | {keys.KEY_CHAPTER_NUMBERS: new_chapters}

    def refresh_cover(self, story: dict) -> bool:
        """Fetch the current Royal Road cover during a story update.

        Royal Road pages are accessed through the configured Anubis shim; the
        image itself is then downloaded from its resolved CDN URL.  Failures
        are non-fatal so a temporary cover/CDN problem never blocks chapters.
        """
        story_id = story.get(keys.KEY_ID)
        source_url = story.get(keys.KEY_SOURCE_URL)
        if not story_id or not source_url:
            return False

        hostname = (urlparse(source_url).hostname or "").lower()
        if hostname not in {"royalroad.com", "www.royalroad.com"}:
            return False

        async def fetch_cover() -> bytes | None:
            from novelcast.services.scrapers.royalroad import HEADERS, scrape_fiction_detail

            async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True, timeout=30) as client:
                detail = await scrape_fiction_detail(client, source_url)
                cover_url = detail.cover_url if detail else None
                if not cover_url:
                    return None

                response = await client.get(urljoin(source_url, cover_url))
                response.raise_for_status()
                return response.content

        try:
            cover_bytes = asyncio.run(fetch_cover())
        except Exception:
            logger.warning("Could not refresh Royal Road cover for story %s", story_id, exc_info=True)
            return False

        if not cover_bytes:
            return False

        story = self.stories_repo.get_by_id(story_id)
        if not isinstance(story, dict):
            story = {}
        local_path = story.get(keys.KEY_LOCAL_PATH)
        if not local_path:
            return False

        return bool(self.pipeline.refresh_cover(story_id, Path(local_path), cover_bytes))

    def refresh_metadata(self, story: dict) -> dict:
        story_id = story.get(keys.KEY_ID)
        source_url = story.get(keys.KEY_SOURCE_URL)
        if not story_id or not source_url:
            return {keys.KEY_STORY_ID: story_id, keys.KEY_SKIPPED: True}

        settings = self._load_patreon_settings(story_id)
        raw = self.orchestrator.check_updates(source_url, story_match=settings.get(keys.KEY_CHAPTER_REGEX))
        if self._extract_metadata(raw) is None:
            raise RuntimeError(errors.source_metadata_missing(story_id))

        parsed = {keys.KEY_SOURCE_URL: source_url}
        self._update_story_metadata(story_id, raw, parsed)
        self.pipeline.write_metadata_file(story_id)
        self._emit(
            "story_updated",
            {keys.KEY_STORY_ID: story_id, keys.KEY_TITLE: parsed.get(keys.KEY_TITLE) or story.get(keys.KEY_TITLE)},
        )
        return {keys.KEY_STORY_ID: story_id, keys.KEY_TITLE: parsed.get(keys.KEY_TITLE) or story.get(keys.KEY_TITLE)}

    def _handle_integrity_failure(self, story_id: int, source_url: str, check: dict, download_id: str | None) -> None:
        restored = check.get(keys.KEY_RESTORED, [])
        not_in_epub = check.get(keys.KEY_NOT_IN_EPUB, [])
        needs_redownload = check.get(keys.KEY_NEEDS_REDOWNLOAD, False)

        if restored:
            logger.info(
                "integrity_check: story %s restored %d chapter(s) from local EPUB: %s",
                story_id,
                len(restored),
                restored,
            )

        if not_in_epub:
            logger.warning(
                "integrity_check: story %s has %d chapter(s) missing from both disk and EPUB "
                "(likely removed from site): %s",
                story_id,
                len(not_in_epub),
                not_in_epub,
            )
            self._emit(
                "integrity_warning",
                {
                    keys.KEY_STORY_ID: story_id,
                    keys.KEY_SOURCE_URL: source_url,
                    keys.KEY_NOT_IN_EPUB: not_in_epub,
                    keys.KEY_MESSAGE: f"{len(not_in_epub)} chapter could not be restored",
                },
            )

        if needs_redownload:
            logger.warning(
                "integrity_check: story %s has missing files and no local EPUB — triggering redownload",
                story_id,
            )
            self._emit(
                "integrity_redownload",
                {
                    keys.KEY_STORY_ID: story_id,
                    keys.KEY_SOURCE_URL: source_url,
                    keys.KEY_MESSAGE: "Missing chapter files detected. Re-downloading from source.",
                },
            )
            try:
                settings = self._load_patreon_settings(story_id)
                raw = self._download_raw(source_url, story_match=settings.get(keys.KEY_CHAPTER_REGEX))
                parsed = self._parse_raw(raw, settings=settings)
                self._align_patreon_numbering(story_id, raw, parsed)
                self._update_story_metadata(story_id, raw, parsed)
                self.pipeline.persist(story_id, parsed)
                logger.info("integrity_check: redownload complete for story %s", story_id)
            except Exception:
                logger.exception("integrity_check: redownload failed for story %s", story_id)

    def sync_story(self, story: dict) -> dict:
        return self.update_story(story)

    def check_story_updates(self, story: dict) -> dict:
        story_id = story.get(keys.KEY_ID)
        source_url = story.get(keys.KEY_SOURCE_URL)
        if not story_id or not source_url:
            return {
                keys.KEY_STORY_ID: story_id,
                keys.KEY_PENDING_CHAPTERS: 0,
                keys.KEY_CHAPTER_NUMBERS: [],
                keys.KEY_SKIPPED: True,
            }

        settings = self._load_patreon_settings(story_id)  # NEW
        raw = self.orchestrator.check_updates(source_url, story_match=settings.get(keys.KEY_CHAPTER_REGEX))
        if self._extract_metadata(raw) is not None:
            self._update_story_metadata(story_id, raw, {keys.KEY_SOURCE_URL: source_url})

        online_numbers = self._online_chapter_numbers(raw)
        local_numbers = self.pipeline.chapters_repo.get_chapter_numbers(story_id)
        pending = sorted(number for number in online_numbers if number not in local_numbers)
        online_latest = max(online_numbers, default=0)
        local_latest = max(local_numbers, default=0)
        source_latest = self._latest_source_chapter(raw)
        local_chapters = self.pipeline.chapters_repo.get_by_story(story_id)
        local_latest_chapter = max(
            local_chapters,
            key=lambda chapter: chapter.get(keys.KEY_CHAPTER_NUMBER) or 0,
            default={},
        )
        source_latest_title = source_latest.get(keys.KEY_TITLE)
        local_latest_title = local_latest_chapter.get(keys.KEY_TITLE)
        source_latest_number = self._chapter_number(source_latest_title)
        local_latest_number = self._chapter_number(local_latest_title)
        same_latest_title = bool(source_latest_title and local_latest_title) and (
            self._normalize_chapter_title(source_latest_title) == self._normalize_chapter_title(local_latest_title)
        )
        source_has_newer_number = (
            source_latest_number is not None
            and local_latest_number is not None
            and source_latest_number > local_latest_number
        )
        listing_is_shorter = bool(online_numbers) and online_latest < local_latest
        latest_item_is_announcement = bool(source_latest_title) and source_latest_number is None
        requires_full_update = source_has_newer_number or (
            listing_is_shorter and not same_latest_title and not latest_item_is_announcement
        )
        up_to_date = bool(online_numbers) and not pending and not requires_full_update

        if listing_is_shorter and latest_item_is_announcement:
            logger.info(
                "Ignoring shorter source listing ending in a non-chapter announcement: "
                "story=%s source_title=%r online=%s local=%s",
                story_id,
                source_latest_title,
                online_latest,
                local_latest,
            )

        if requires_full_update:
            logger.warning(
                "The source's latest chapter is newer or its metadata listing is incomplete: "
                "story=%s source_title=%r source_number=%s local_title=%r local_number=%s "
                "online=%s local=%s; requiring a full update",
                story_id,
                source_latest_title,
                source_latest_number,
                local_latest_title,
                local_latest_number,
                online_latest,
                local_latest,
            )

        return {
            keys.KEY_STORY_ID: story_id,
            keys.KEY_TITLE: raw.get(keys.KEY_TITLE) or story.get(keys.KEY_TITLE),
            keys.KEY_PENDING_CHAPTERS: len(pending),
            keys.KEY_CHAPTER_NUMBERS: pending,
            keys.KEY_ONLINE_CHAPTERS: len(online_numbers),
            keys.KEY_LOCAL_CHAPTERS: len(local_numbers),
            keys.KEY_UP_TO_DATE: up_to_date,
            keys.KEY_REQUIRES_FULL_UPDATE: requires_full_update,
            keys.KEY_SOURCE_LATEST_TITLE: source_latest_title,
            keys.KEY_SOURCE_LATEST_NUMBER: source_latest_number,
            keys.KEY_LOCAL_LATEST_TITLE: local_latest_title,
            keys.KEY_LOCAL_LATEST_NUMBER: local_latest_number,
            keys.KEY_SOURCE_CHAPTERS: self._source_chapter_listing(raw),
        }

    def _source_chapter_listing(self, raw: dict) -> list[dict]:
        """The source's chapter titles in listing order, numbered by position."""
        titles: list[str | None] = []
        raw_metadata = raw.get(keys.KEY_RAW)
        if not isinstance(raw_metadata, dict):
            raw_metadata = {}

        for chapters in (
            raw.get(keys.KEY_CHAPTERS),
            raw_metadata.get(keys.KEY_ZCHAPTERS),
            raw_metadata.get(keys.KEY_CHAPTERS),
        ):
            if not isinstance(chapters, list) or not chapters:
                continue
            for item in chapters:
                metadata = item[1] if isinstance(item, (list, tuple)) and len(item) > 1 else item
                if isinstance(metadata, dict):
                    value = metadata.get(keys.KEY_TITLE) or metadata.get(keys.KEY_NAME)
                else:
                    value = metadata if isinstance(metadata, str) else None
                titles.append(str(value) if value else None)
            break

        return [
            {keys.KEY_NUMBER: position, keys.KEY_SOURCE_POSITION: position, keys.KEY_TITLE: title}
            for position, title in enumerate(titles, start=1)
        ]

    def _latest_source_chapter(self, raw: dict) -> dict:
        raw_metadata = raw.get(keys.KEY_RAW)
        if not isinstance(raw_metadata, dict):
            raw_metadata = {}

        for chapters_key in (keys.KEY_ZCHAPTERS, keys.KEY_CHAPTERS):
            chapters = raw_metadata.get(chapters_key)
            if not isinstance(chapters, list):
                continue
            for item in reversed(chapters):
                metadata = item[1] if isinstance(item, (list, tuple)) and len(item) > 1 else item
                if isinstance(metadata, dict):
                    title = metadata.get(keys.KEY_TITLE) or metadata.get(keys.KEY_NAME)
                    if title:
                        return {keys.KEY_TITLE: str(title)}
                elif isinstance(metadata, str) and metadata.strip():
                    return {keys.KEY_TITLE: metadata.strip()}

        chapters = raw.get(keys.KEY_CHAPTERS)
        if isinstance(chapters, list):
            for chapter in reversed(chapters):
                if isinstance(chapter, dict) and chapter.get(keys.KEY_TITLE):
                    return {keys.KEY_TITLE: str(chapter[keys.KEY_TITLE])}

        return {}

    @staticmethod
    def _chapter_number(title: str | None) -> int | None:
        if not title:
            return None

        match = re.search(r"\b(?:chapter|ch\.?)\s*[:#]?\s*#?\s*(\d+)\b", title, re.IGNORECASE)
        if match:
            return int(match.group(1))

        match = re.match(r"\s*\[?(\d+)(?:\.\d+)?(?:\s|[.):-])", title)
        return int(match.group(1)) if match else None

    @staticmethod
    def _chapter_series_identity(title: str | None) -> str | None:
        if not title:
            return None

        # Ignore leading book/volume metadata, e.g. [BOOK 5 FINALE].
        title = re.sub(
            r"^\s*\[(?:book|volume|vol\.?)\s+[^\]]+\]\s*",
            "",
            title,
            flags=re.IGNORECASE,
        )

        match = re.search(
            r"\b(?:chapter|ch\.?)\s*#?\s*\d+\b",
            title,
            re.IGNORECASE,
        )
        if not match:
            return None

        prefix = re.sub(r"[\W_]+", " ", title[:match.start()]).strip().casefold()
        return prefix or None

    @staticmethod
    def _normalize_chapter_title(title: str | None) -> str:
        normalized = title or ""
        chapter_match = re.search(r"\b(?:chapter|ch\.?)\s*#?\s*\d+\b", normalized, re.IGNORECASE)
        if chapter_match:
            normalized = normalized[chapter_match.end() :]
        else:
            normalized = re.sub(r"^\s*\[?\d+(?:\.\d+)?\s*", "", normalized)
        return re.sub(r"[\W_]+", " ", normalized).strip().casefold()

    @staticmethod
    def _normalize_chapter_identity(title: str | None) -> str:
        normalized = StoryDownloadService._normalize_chapter_title(title)
        if not normalized:
            normalized = title or ""
        return re.sub(r"[\W_]+", " ", normalized).strip().casefold()

    def _reconcile_newer_source_chapters(
        self,
        downloaded_chapters: list[dict],
        local_chapters: list[dict],
        local_latest: int,
    ) -> list[dict] | None:
        if not downloaded_chapters:
            logger.warning("Cannot reconcile shorter EPUB because it contains no parsed chapters")
            return None

        label_reconciled = self._reconcile_by_captured_label(
            downloaded_chapters,
            local_chapters,
            local_latest,
        )
        if label_reconciled is not None:
            return label_reconciled

        latest_local = max(
            local_chapters,
            key=lambda chapter: chapter.get(keys.KEY_CHAPTER_NUMBER) or 0,
            default=None,
        )
        if latest_local and self._chapter_series_identity(
            latest_local.get(keys.KEY_TITLE)
        ):
            logger.warning(
                "Cannot safely reconcile shorter EPUB using title offsets "
                "because the latest local chapter identifies a series"
            )
            return None

        local_titles: dict[str, list[int]] = {}
        for chapter in local_chapters:
            number = chapter.get(keys.KEY_CHAPTER_NUMBER)
            title = self._normalize_chapter_identity(chapter.get(keys.KEY_TITLE))
            if number is not None and title:
                local_titles.setdefault(title, []).append(number)

        offsets: dict[int, int] = {}
        anchors: list[tuple[int, int]] = []
        for chapter in downloaded_chapters:
            title = self._normalize_chapter_identity(chapter.get(keys.KEY_TITLE))
            matches = local_titles.get(title, [])
            if title and len(matches) == 1:
                offset = matches[0] - chapter[keys.KEY_NUMBER]
                offsets[offset] = offsets.get(offset, 0) + 1
                anchors.append((offset, matches[0]))

        if not offsets:
            logger.warning(
                "Cannot reconcile shorter EPUB because no unique chapter-title anchors matched: downloaded=%s local=%s",
                len(downloaded_chapters),
                len(local_chapters),
            )
            return None

        recent_anchors = [
            (offset, local_number) for offset, local_number in anchors if local_number >= local_latest - 20
        ]
        recent_offsets: dict[int, int] = {}
        for offset, _ in recent_anchors:
            recent_offsets[offset] = recent_offsets.get(offset, 0) + 1

        if recent_offsets:
            best_offset, recent_anchor_count = max(
                recent_offsets.items(),
                key=lambda item: item[1],
            )
        else:
            best_offset, recent_anchor_count = 0, 0

        if recent_anchor_count >= 2 and not any(
            offset != best_offset and count == recent_anchor_count for offset, count in recent_offsets.items()
        ):
            matching_local_numbers = [local_number for offset, local_number in recent_anchors if offset == best_offset]
        else:
            best_offset, anchor_count = max(offsets.items(), key=lambda item: item[1])
            if anchor_count < 3 or any(
                offset != best_offset and count == anchor_count for offset, count in offsets.items()
            ):
                logger.warning(
                    "Cannot reconcile shorter EPUB because title anchors do not establish a "
                    "consistent offset: anchors=%s offsets=%s",
                    anchor_count,
                    offsets,
                )
                return None
            matching_local_numbers = [local_number for offset, local_number in anchors if offset == best_offset]

        if not matching_local_numbers or max(matching_local_numbers) < local_latest - 20:
            logger.warning(
                "Cannot reconcile shorter EPUB because title anchors are too far behind the "
                "library latest: nearest_anchor=%s database_latest=%s",
                max(matching_local_numbers, default=None),
                local_latest,
            )
            return None

        mapped_latest = downloaded_chapters[-1][keys.KEY_NUMBER] + best_offset
        if mapped_latest <= local_latest:
            return []

        newer = []
        for chapter in downloaded_chapters:
            number = chapter[keys.KEY_NUMBER] + best_offset
            if number <= local_latest:
                continue
            newer.append({**chapter, keys.KEY_NUMBER: number})

        if newer and newer[-1][keys.KEY_NUMBER] == mapped_latest:
            return newer

        logger.warning(
            "Cannot reconcile shorter EPUB because mapped chapter order is inconsistent: "
            "mapped_latest=%s appended_latest=%s",
            mapped_latest,
            newer[-1][keys.KEY_NUMBER] if newer else None,
        )
        return None

    def _reconcile_by_captured_label(
        self,
        downloaded_chapters: list[dict],
        local_chapters: list[dict],
        local_latest: int,
    ) -> list[dict] | None:
        if not self.chapter_filter:
            return None

        patterns = [re.compile(pattern, re.IGNORECASE) for pattern in self.chapter_filter.get_enabled_regexes()]

        def chapter_label(chapter: dict) -> Decimal | None:
            value = chapter.get(keys.KEY_LABEL_NUMBER)
            if value is None:
                value = extract_chapter_label(chapter.get(keys.KEY_TITLE), patterns)
            if value is None:
                return None
            try:
                return Decimal(str(value))
            except InvalidOperation:
                return None

        latest_local = max(
            local_chapters,
            key=lambda chapter: chapter.get(keys.KEY_CHAPTER_NUMBER) or 0,
            default=None,
        )
        if latest_local is None:
            return None

        latest_local_label = chapter_label(latest_local)
        if latest_local_label is None:
            return None

        # If the latest local title identifies a series, use that identity
        # to exclude interleaved spin-off chapters from reconciliation.
        series_identity = self._chapter_series_identity(
            latest_local.get(keys.KEY_TITLE)
        )

        relevant_chapters = downloaded_chapters

        if series_identity:
            identified_chapters = [
                (chapter, self._chapter_series_identity(chapter.get(keys.KEY_TITLE)))
                for chapter in downloaded_chapters
            ]

            # Unknown identities are ambiguous: fail safely rather than
            # risk importing a chapter from another series.
            if any(identity is None for _, identity in identified_chapters):
                return None

            relevant_chapters = [
                chapter
                for chapter, identity in identified_chapters
                if identity == series_identity
            ]

        if not relevant_chapters:
            return None

        labels = [chapter_label(chapter) for chapter in relevant_chapters]
        if any(label is None for label in labels):
            return None

        if any(
            current < previous
            for previous, current in zip(labels, labels[1:], strict=False)
        ):
            return None

        latest_identity = self._normalize_chapter_identity(
            latest_local.get(keys.KEY_TITLE)
        )

        exact_anchors = [
            chapter
            for chapter, label in zip(relevant_chapters, labels, strict=True)
            if label == latest_local_label
            and self._normalize_chapter_identity(chapter.get(keys.KEY_TITLE))
            == latest_identity
        ]

        if len(exact_anchors) == 1:
            anchor_found = True
        else:
            local_label_matches = [
                chapter
                for chapter in local_chapters
                if chapter_label(chapter) == latest_local_label
            ]
            downloaded_label_matches = [
                label for label in labels if label == latest_local_label
            ]

            # A unique captured chapter label can safely bridge title edits,
            # but repeated labels (for example, split parts) remain ambiguous.
            anchor_found = (
                len(local_label_matches) == 1
                and len(downloaded_label_matches) == 1
            )

        if not anchor_found:
            return None

        if labels[-1] <= latest_local_label:
            return []

        newer = []
        next_number = local_latest + 1

        for chapter, label in zip(relevant_chapters, labels, strict=True):
            if label <= latest_local_label:
                continue

            newer.append({**chapter, keys.KEY_NUMBER: next_number})
            next_number += 1

        logger.info(
            "Aligned shorter EPUB using captured chapter labels: "
            "anchor=%s latest=%s appended=%s series=%s",
            latest_local_label,
            labels[-1],
            len(newer),
            series_identity,
        )
        return newer

    def _online_chapter_numbers(self, raw: dict) -> list[int]:
        raw_metadata = raw.get(keys.KEY_RAW)
        if not isinstance(raw_metadata, dict):
            raw_metadata = {}

        for key in (keys.KEY_NUMCHAPTERS, keys.KEY_NUM_CHAPTERS, keys.KEY_CHAPTER_COUNT):
            value = raw.get(key) or raw_metadata.get(key)
            try:
                count = int(value)
            except (TypeError, ValueError):
                continue
            return list(range(1, count + 1))

        chapters = raw.get(keys.KEY_CHAPTERS) or raw_metadata.get(keys.KEY_CHAPTERS)
        chapters = chapters or raw.get(keys.KEY_ZCHAPTERS) or raw_metadata.get(keys.KEY_ZCHAPTERS)

        if chapters:
            return list(range(1, len(chapters) + 1))

        return []

    def _cleanup_update_staging(self, file_path: str | None, story_id: int) -> None:
        if not file_path:
            return

        staging_path = Path(file_path)
        if staging_path.parent.name.startswith((".fanficfare-update-", ".fanficfare-range-")):
            shutil.rmtree(staging_path.parent, ignore_errors=True)
            return

        if not staging_path.is_file():
            return

        story = self.stories_repo.get_by_id(story_id) or {}
        local_path = story.get(keys.KEY_LOCAL_PATH)
        if local_path:
            try:
                staging_path.resolve().relative_to(Path(local_path).resolve())
            except ValueError:
                pass
            else:
                logger.warning(
                    "Keeping update EPUB because it is inside the saved story directory: %s",
                    staging_path,
                )
                return

        try:
            staging_path.unlink()
            logger.info("Removed unpersisted update EPUB: %s", staging_path)
        except OSError:
            logger.warning(
                "Could not remove unpersisted update EPUB: %s",
                staging_path,
                exc_info=True,
            )

    def _update_story_metadata(self, story_id: int, raw: dict, parsed: dict) -> None:
        metadata = self._extract_metadata(raw)
        current_story = self.stories_repo.get_by_id(story_id)
        if not isinstance(current_story, dict):
            current_story = {}

        def first_present(*values):
            return next(
                (value for value in values if value is not None and value != "" and value != []),
                None,
            )

        if metadata is not None:

            def retain_existing(value, field: str):
                return first_present(value, current_story.get(field))

            def retain_existing_list(name: str):
                value = metadata.get(name)
                if value:
                    return value
                existing = current_story.get(f"{name}_list")
                if existing is not None:
                    return existing
                return self._normalize_metadata_list(current_story.get(name))

            self.stories_repo.update_full_metadata(
                story_id=story_id,
                title=first_present(
                    metadata.get(keys.KEY_TITLE),
                    parsed.get(keys.KEY_TITLE),
                    raw.get(keys.KEY_TITLE),
                    current_story.get(keys.KEY_TITLE),
                    "Unknown",
                ),
                author=first_present(
                    metadata.get(keys.KEY_AUTHOR),
                    parsed.get(keys.KEY_AUTHOR),
                    raw.get(keys.KEY_AUTHOR),
                    current_story.get(keys.KEY_AUTHOR),
                ),
                subtitle=retain_existing(metadata.get(keys.KEY_SUBTITLE), keys.KEY_SUBTITLE),
                description=retain_existing(metadata.get(keys.KEY_DESCRIPTION), keys.KEY_DESCRIPTION),
                publish_year=retain_existing(metadata.get(keys.KEY_PUBLISH_YEAR), keys.KEY_PUBLISH_YEAR),
                language=retain_existing(metadata.get(keys.KEY_LANGUAGE), keys.KEY_LANGUAGE),
                series=retain_existing_list(keys.KEY_SERIES),
                genres=retain_existing_list(keys.KEY_GENRES),
                tags=retain_existing_list(keys.KEY_TAGS),
                source_url=first_present(
                    parsed.get(keys.KEY_SOURCE_URL),
                    raw.get(keys.KEY_URL),
                    current_story.get(keys.KEY_SOURCE_URL),
                ),
                story_site_id=first_present(
                    raw.get(keys.KEY_STORY_SITE_ID),
                    current_story.get(keys.KEY_STORY_SITE_ID),
                ),
            )
            return

        self.stories_repo.update_metadata(
            story_id,
            first_present(
                parsed.get(keys.KEY_TITLE),
                raw.get(keys.KEY_TITLE),
                current_story.get(keys.KEY_TITLE),
                "Unknown",
            ),
            first_present(
                parsed.get(keys.KEY_AUTHOR),
                raw.get(keys.KEY_AUTHOR),
                current_story.get(keys.KEY_AUTHOR),
            ),
        )

    def _extract_metadata(self, raw: dict) -> dict:
        if not raw:
            return None

        raw_metadata = raw.get(keys.KEY_RAW)
        if not isinstance(raw_metadata, dict):
            raw_metadata = {}

        def first_value(*keys):
            for source in (raw, raw_metadata):
                for key in keys:
                    value = source.get(key)
                    if value is not None and value != "":
                        return value
            return None

        title = first_value(keys.KEY_TITLE)
        author = first_value(keys.KEY_AUTHOR)
        subtitle = first_value(keys.KEY_SUBTITLE, keys.KEY_SUBTITLE_TEXT)

        description = first_value(keys.KEY_DESCRIPTION, keys.KEY_SUMMARY)
        if isinstance(description, str):
            description = clean_html_description(description)

        publish_year = self._parse_publish_year(first_value(keys.KEY_DATE_PUBLISHED, keys.KEY_PUBLISHED, keys.KEY_YEAR))

        language = first_value(keys.KEY_LANGUAGE, keys.KEY_LANGCODE)

        series = self._normalize_metadata_list(first_value(keys.KEY_SERIES, keys.KEY_SERIES_NAME, keys.KEY_SERIES_INFO))
        genres = self._normalize_metadata_list(first_value(keys.KEY_GENRE, keys.KEY_GENRES))
        tags = self._normalize_metadata_list(first_value(keys.KEY_SUBJECT_TAGS, keys.KEY_TAGS, keys.KEY_SUBJECTS))

        metadata = {
            keys.KEY_TITLE: title,
            keys.KEY_AUTHOR: author,
            keys.KEY_SUBTITLE: subtitle,
            keys.KEY_DESCRIPTION: description,
            keys.KEY_PUBLISH_YEAR: publish_year,
            keys.KEY_LANGUAGE: language,
            keys.KEY_SERIES: series,
            keys.KEY_GENRES: genres,
            keys.KEY_TAGS: tags,
        }

        if not title and not author and not description:
            return None

        return metadata

    def _parse_publish_year(self, value):
        if value is None:
            return None
        if isinstance(value, int):
            return value

        raw_value = str(value).strip()
        if not raw_value:
            return None

        match = re.search(r"(\d{4})", raw_value)
        if match:
            try:
                return int(match.group(1))
            except ValueError:
                return None

        try:
            return int(raw_value)
        except ValueError:
            return None

    def _normalize_metadata_list(self, value):
        if value is None:
            return []
        if isinstance(value, str):
            return [item.strip() for item in re.split(r"[;,]", value) if item.strip()]
        if isinstance(value, (list, tuple, set)):
            return [str(item).strip() for item in value if str(item).strip()]
        return [str(value).strip()] if str(value).strip() else []

    def _emit(self, event_type: str, payload: dict):
        if self.notifier:
            try:
                self.notifier(event_type, payload)
            except Exception:
                logger.exception("Notifier failed for %s", event_type)