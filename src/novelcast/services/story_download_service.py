# novelcast/services/story_download_service.py

import asyncio
import inspect
import logging
import re
import shutil
import uuid
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx

from novelcast.core import setting_keys
from novelcast.utils.html import clean_html_description
from novelcast.utils.url import normalize_story_url

logger = logging.getLogger(__name__)

_PATREON_SETTING_KEYS = ("chapter_regex", "content_source", "filename_pattern")


class StoryDownloadService:
    def __init__(
        self,
        orchestrator,
        pipeline,
        parser,
        stories_repo,
        settings_service,
        notifier=None,
    ):
        self.orchestrator = orchestrator
        self.pipeline = pipeline
        self.parser = parser
        self.stories_repo = stories_repo
        self.notifier = notifier
        self.settings_service = settings_service

    def _download_raw(
        self,
        url: str,
        progress_callback=None,
        story_match: str | None = None,
        existing_epub: Path | None = None,
    ) -> dict:
        return self.orchestrator.download(
            url,
            progress_callback=progress_callback,
            story_match=story_match,
            existing_epub=str(existing_epub) if existing_epub else None,
        )

    def _parse_raw(self, raw: dict, settings: dict | None = None) -> dict:
        if settings and "settings" in inspect.signature(self.parser.parse).parameters:
            parsed = self.parser.parse(raw, settings=settings)
        else:
            parsed = self.parser.parse(raw)
        parsed["source_url"] = raw.get("url") or raw.get("source_url")
        parsed["source_file_path"] = raw.get("file_path")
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
            self.stories_repo.set_story_setting(story_id, "patreon.chapter_regex", chapter_regex)
        if content_source:
            self.stories_repo.set_story_setting(story_id, "patreon.content_source", content_source)
        if filename_pattern:
            self.stories_repo.set_story_setting(story_id, "patreon.filename_pattern", filename_pattern)

    def _filter_chapters(self, parsed: dict, selected_chapters: list[int]) -> dict:
        if not selected_chapters:
            return parsed

        selected_set = set(selected_chapters)
        original_chapters = parsed.get("chapters", [])
        filtered = [ch for ch in original_chapters if ch.get("number") in selected_set]
        logger.debug("Filtered chapters from %d to %d", len(original_chapters), len(filtered))
        parsed["chapters"] = filtered
        return parsed

    def _persist_story(self, story_id: int, raw: dict, parsed: dict) -> list[int]:
        self._update_story_metadata(story_id, raw, parsed)

        if raw.get("file_path"):
            self.pipeline.persist(story_id, parsed)
        else:
            return self.pipeline.append_new_chapters(story_id, parsed)

        return [ch["number"] for ch in parsed.get("chapters", [])]

    def add_story(
        self,
        url: str,
        selected_chapters: list[int] | None = None,
        story_match: str | None = None,
        content_source: str | None = None,
        filename_pattern: str | None = None,
    ):
        logger.debug("Story download requested of URL: %s", url)
        if selected_chapters:
            logger.debug("Filtering to selected chapters: %s", selected_chapters)
        if story_match:
            logger.debug("Filtering by regex: %s", story_match)

        normalized_url = normalize_story_url(url)
        download_id = str(uuid.uuid4())
        self._emit(
            "download_started",
            {"download_id": download_id, "source_url": normalized_url},
        )

        try:
            existing = self.stories_repo.get_by_url(normalized_url)
            if existing:
                self._emit(
                    "download_finished",
                    {
                        "download_id": download_id,
                        "story_id": existing["id"],
                        "title": existing.get("title"),
                    },
                )
                return existing["id"]

            def progress(message: str, progress_value: int | None = None):
                self._emit(
                    "download_progress",
                    {
                        "download_id": download_id,
                        "source_url": normalized_url,
                        "progress": progress_value,
                        "indeterminate": progress_value is None,
                    },
                )

            raw = self._download_raw(normalized_url, progress_callback=progress, story_match=story_match)
            source_url = raw.get("url") or normalized_url

            story_id = self.stories_repo.create(
                raw.get("title") or "Unknown",
                raw.get("author"),
                source_url,
            )

            # Persist Patreon-specific per-story settings now that story_id exists.
            request_settings = {}
            if story_match:
                request_settings["chapter_regex"] = story_match
            if content_source:
                request_settings["content_source"] = content_source
            if filename_pattern:
                request_settings["filename_pattern"] = filename_pattern

            if request_settings:
                self._save_patreon_settings(
                    story_id,
                    chapter_regex=request_settings.get("chapter_regex"),
                    content_source=request_settings.get("content_source"),
                    filename_pattern=request_settings.get("filename_pattern"),
                )

            parsed = self._parse_raw(raw, settings=request_settings)

            if selected_chapters:
                parsed = self._filter_chapters(parsed, selected_chapters)

            self._update_story_metadata(story_id, raw, parsed)

            author_name = parsed.get("author") or raw.get("author")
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
                        title=parsed.get("title") or raw.get("title") or "Unknown",
                        author=parsed.get("author") or raw.get("author"),
                        link=parsed.get("source_url") or raw.get("url") or normalized_url,
                    )
                except Exception:
                    logger.exception("Failed to send telegram notification")

            check = self.pipeline.integrity_check(story_id)
            if not check["ok"]:
                self._handle_integrity_failure(story_id, normalized_url, check, download_id)

            self._emit(
                "download_finished",
                {
                    "download_id": download_id,
                    "story_id": story_id,
                    "title": parsed.get("title"),
                },
            )

            return story_id

        except Exception as e:
            self._emit(
                "download_failed",
                {
                    "download_id": download_id,
                    "source_url": normalized_url,
                    "error": str(e),
                },
            )
            raise

    def update_story(self, story: dict) -> dict:
        story_id = story.get("id")
        source_url = story.get("source_url")
        title = story.get("title")
        if not story_id or not source_url:
            return {"story_id": story_id, "new_chapters": 0, "skipped": True}

        logger.info(
            "Updating story",
            extra={"story_name": title, "story_id": story_id, "source_url": source_url},
        )
        self._emit(
            "update_story_started",
            {
                "story_id": story_id,
                "title": title,
                "source_url": source_url,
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
            requires_full_update = bool(update_check.get("requires_full_update"))
            if update_check.get("up_to_date"):
                integrity = self.pipeline.integrity_check(story_id)
                if not integrity["ok"]:
                    self._handle_integrity_failure(story_id, source_url, integrity, download_id=None)

                logger.info(
                    "Story has no pending chapters: story=%s online=%s local=%s",
                    story_id,
                    update_check["online_chapters"],
                    update_check["local_chapters"],
                )
                self._emit(
                    "update_finished",
                    {"story_id": story_id, "title": title, "new_chapters": 0},
                )
                return {
                    "story_id": story_id,
                    "new_chapters": 0,
                    "chapter_numbers": [],
                    "up_to_date": True,
                }

        settings = self._load_patreon_settings(story_id)
        existing_epub = None
        if not requires_full_update:
            existing_epub = self.pipeline.get_local_epub_path(story_id)
            if existing_epub and "conflicted" in existing_epub.name.casefold():
                logger.warning(
                    "Ignoring conflicted EPUB copy and downloading a fresh EPUB: story=%s path=%s",
                    story_id,
                    existing_epub,
                )
                existing_epub = None

        if requires_full_update:
            logger.info(
                "Using a fresh EPUB download because the update check was incomplete: story=%s",
                story_id,
            )

        raw = self._download_raw(
            source_url,
            story_match=settings.get("chapter_regex"),
            existing_epub=existing_epub,
        )
        staged_epub = raw.get("file_path")
        try:
            parsed = self._parse_raw(raw, settings=settings)
            if requires_full_update:
                local_numbers = self.pipeline.chapters_repo.get_chapter_numbers(story_id)
                parsed_numbers = [chapter["number"] for chapter in parsed.get("chapters", [])]
                local_latest = max(local_numbers, default=0)
                parsed_count = max(parsed_numbers, default=0)
                expected_latest_number = update_check.get("source_latest_number")
                downloaded_latest_title = max(
                    parsed.get("chapters", []),
                    key=lambda chapter: chapter.get("number") or 0,
                    default={},
                ).get("title")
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
                        "The downloaded EPUB does not contain the source's latest chapter "
                        f"(chapter {downloaded_latest_number}; source has chapter "
                        f"{expected_latest_number}). Existing chapters were preserved; try again later."
                    )

                if parsed_count < local_latest:
                    local_chapters = self.pipeline.chapters_repo.get_by_story(story_id)
                    reconciled = self._reconcile_newer_source_chapters(
                        parsed.get("chapters", []),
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
                        raise RuntimeError(
                            "The fresh EPUB has fewer parsed chapters than the library, "
                            "and its chapter titles could not be safely aligned. "
                            "Existing chapters were preserved; try again later."
                        )

                    parsed["chapters"] = reconciled
                    # A partial EPUB must not replace the library's existing EPUB.
                    parsed["source_file_path"] = None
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

            check = self.pipeline.integrity_check(story_id)
            if not check["ok"]:
                self._handle_integrity_failure(story_id, source_url, check, download_id=None)
        finally:
            self._cleanup_update_staging(staged_epub)

        final_title = parsed.get("title") or title

        if new_chapters:
            self._emit(
                "update_progress",
                {
                    "story_id": story_id,
                    "title": final_title,
                    "new_chapters": len(new_chapters),
                },
            )
            self._emit(
                "sync_story_updated",
                {
                    "story_id": story_id,
                    "title": final_title,
                    "new_chapters": len(new_chapters),
                },
            )

            telegram = getattr(self, "telegram", None)
            if (
                telegram
                and story.get("telegram_notifications", True)
                and self.settings_service.get(setting_keys.TELEGRAM_SETTINGS.ENABLED).value
            ):
                logger.info("telegram msg notify_story_updated")
                try:
                    telegram.notify_story_updated(
                        title=final_title,
                        author=parsed.get("author"),
                        link=source_url,
                        new_chapters=len(new_chapters),
                    )
                except Exception:
                    logger.exception("Failed to send telegram notification")

        self._emit(
            "update_finished",
            {
                "story_id": story_id,
                "title": final_title,
                "new_chapters": len(new_chapters),
            },
        )

        return {
            "story_id": story_id,
            "new_chapters": len(new_chapters),
            "chapter_numbers": new_chapters,
        }

    def refresh_cover(self, story: dict) -> bool:
        """Fetch the current Royal Road cover during a story update.

        Royal Road pages are accessed through the configured Anubis shim; the
        image itself is then downloaded from its resolved CDN URL.  Failures
        are non-fatal so a temporary cover/CDN problem never blocks chapters.
        """
        story_id = story.get("id")
        source_url = story.get("source_url")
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

        story = self.stories_repo.get_by_id(story_id) or {}
        local_path = story.get("local_path")
        if not local_path:
            return False

        return bool(self.pipeline.refresh_cover(story_id, Path(local_path), cover_bytes))

    def refresh_metadata(self, story: dict) -> dict:
        story_id = story.get("id")
        source_url = story.get("source_url")
        if not story_id or not source_url:
            return {"story_id": story_id, "skipped": True}

        settings = self._load_patreon_settings(story_id)
        raw = self.orchestrator.check_updates(source_url, story_match=settings.get("chapter_regex"))
        if self._extract_metadata(raw) is None:
            raise RuntimeError(f"The source returned no metadata for story {story_id}.")

        parsed = {"source_url": source_url}
        self._update_story_metadata(story_id, raw, parsed)
        self.pipeline.write_metadata_file(story_id)
        self._emit("story_updated", {"story_id": story_id, "title": parsed.get("title") or story.get("title")})
        return {"story_id": story_id, "title": parsed.get("title") or story.get("title")}

    def _handle_integrity_failure(self, story_id: int, source_url: str, check: dict, download_id: str | None) -> None:
        restored = check.get("restored", [])
        not_in_epub = check.get("not_in_epub", [])
        needs_redownload = check.get("needs_redownload", False)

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
                    "story_id": story_id,
                    "source_url": source_url,
                    "not_in_epub": not_in_epub,
                    "message": f"{len(not_in_epub)} chapter could not be restored",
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
                    "story_id": story_id,
                    "source_url": source_url,
                    "message": "Missing chapter files detected. Re-downloading from source.",
                },
            )
            try:
                settings = self._load_patreon_settings(story_id)
                raw = self._download_raw(source_url, story_match=settings.get("chapter_regex"))
                parsed = self._parse_raw(raw, settings=settings)
                self._update_story_metadata(story_id, raw, parsed)
                self.pipeline.persist(story_id, parsed)
                logger.info("integrity_check: redownload complete for story %s", story_id)
            except Exception:
                logger.exception("integrity_check: redownload failed for story %s", story_id)

    def sync_story(self, story: dict) -> dict:
        return self.update_story(story)

    def check_story_updates(self, story: dict) -> dict:
        story_id = story.get("id")
        source_url = story.get("source_url")
        if not story_id or not source_url:
            return {
                "story_id": story_id,
                "pending_chapters": 0,
                "chapter_numbers": [],
                "skipped": True,
            }

        settings = self._load_patreon_settings(story_id)  # NEW
        raw = self.orchestrator.check_updates(source_url, story_match=settings.get("chapter_regex"))
        if self._extract_metadata(raw) is not None:
            self._update_story_metadata(story_id, raw, {"source_url": source_url})

        online_numbers = self._online_chapter_numbers(raw)
        local_numbers = self.pipeline.chapters_repo.get_chapter_numbers(story_id)
        pending = sorted(number for number in online_numbers if number not in local_numbers)
        online_latest = max(online_numbers, default=0)
        local_latest = max(local_numbers, default=0)
        source_latest = self._latest_source_chapter(raw)
        local_chapters = self.pipeline.chapters_repo.get_by_story(story_id)
        local_latest_chapter = max(
            local_chapters,
            key=lambda chapter: chapter.get("chapter_number") or 0,
            default={},
        )
        source_latest_title = source_latest.get("title")
        local_latest_title = local_latest_chapter.get("title")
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
        requires_full_update = source_has_newer_number or (listing_is_shorter and not same_latest_title)
        up_to_date = bool(online_numbers) and not pending and not requires_full_update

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
            "story_id": story_id,
            "title": raw.get("title") or story.get("title"),
            "pending_chapters": len(pending),
            "chapter_numbers": pending,
            "online_chapters": len(online_numbers),
            "local_chapters": len(local_numbers),
            "up_to_date": up_to_date,
            "requires_full_update": requires_full_update,
            "source_latest_title": source_latest_title,
            "source_latest_number": source_latest_number,
            "local_latest_title": local_latest_title,
            "local_latest_number": local_latest_number,
        }

    def _latest_source_chapter(self, raw: dict) -> dict:
        raw_metadata = raw.get("raw")
        if not isinstance(raw_metadata, dict):
            raw_metadata = {}

        for chapters_key in ("zchapters", "chapters"):
            chapters = raw_metadata.get(chapters_key)
            if not isinstance(chapters, list):
                continue
            for item in reversed(chapters):
                metadata = item[1] if isinstance(item, (list, tuple)) and len(item) > 1 else item
                if isinstance(metadata, dict):
                    title = metadata.get("title") or metadata.get("name")
                    if title:
                        return {"title": str(title)}
                elif isinstance(metadata, str) and metadata.strip():
                    return {"title": metadata.strip()}

        chapters = raw.get("chapters")
        if isinstance(chapters, list):
            for chapter in reversed(chapters):
                if isinstance(chapter, dict) and chapter.get("title"):
                    return {"title": str(chapter["title"])}

        return {}

    @staticmethod
    def _chapter_number(title: str | None) -> int | None:
        if not title:
            return None

        match = re.search(r"\b(?:chapter|ch\.?)\s*#?\s*(\d+)\b", title, re.IGNORECASE)
        if match:
            return int(match.group(1))

        match = re.match(r"\s*\[?(\d+)(?:\.\d+)?(?:\s|[.):-])", title)
        return int(match.group(1)) if match else None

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

        local_titles: dict[str, list[int]] = {}
        for chapter in local_chapters:
            number = chapter.get("chapter_number")
            title = self._normalize_chapter_identity(chapter.get("title"))
            if number is not None and title:
                local_titles.setdefault(title, []).append(number)

        offsets: dict[int, int] = {}
        anchors: list[tuple[int, int]] = []
        for chapter in downloaded_chapters:
            title = self._normalize_chapter_identity(chapter.get("title"))
            matches = local_titles.get(title, [])
            if title and len(matches) == 1:
                offset = matches[0] - chapter["number"]
                offsets[offset] = offsets.get(offset, 0) + 1
                anchors.append((offset, matches[0]))

        if not offsets:
            logger.warning(
                "Cannot reconcile shorter EPUB because no unique chapter-title anchors matched: "
                "downloaded=%s local=%s",
                len(downloaded_chapters),
                len(local_chapters),
            )
            return None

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

        matching_local_numbers = [
            local_number for offset, local_number in anchors if offset == best_offset
        ]
        if not matching_local_numbers or max(matching_local_numbers) < local_latest - 20:
            logger.warning(
                "Cannot reconcile shorter EPUB because title anchors are too far behind the "
                "library latest: nearest_anchor=%s database_latest=%s",
                max(matching_local_numbers, default=None),
                local_latest,
            )
            return None

        mapped_latest = downloaded_chapters[-1]["number"] + best_offset
        if mapped_latest <= local_latest:
            return []

        newer = []
        for chapter in downloaded_chapters:
            number = chapter["number"] + best_offset
            if number <= local_latest:
                continue
            newer.append({**chapter, "number": number})

        if newer and newer[-1]["number"] == mapped_latest:
            return newer

        logger.warning(
            "Cannot reconcile shorter EPUB because mapped chapter order is inconsistent: "
            "mapped_latest=%s appended_latest=%s",
            mapped_latest,
            newer[-1]["number"] if newer else None,
        )
        return None

    def _online_chapter_numbers(self, raw: dict) -> list[int]:
        raw_metadata = raw.get("raw")
        if not isinstance(raw_metadata, dict):
            raw_metadata = {}

        for key in ("numChapters", "num_chapters", "chapter_count"):
            value = raw.get(key) or raw_metadata.get(key)
            try:
                count = int(value)
            except (TypeError, ValueError):
                continue
            return list(range(1, count + 1))

        chapters = raw.get("chapters") or raw_metadata.get("chapters")
        chapters = chapters or raw.get("zchapters") or raw_metadata.get("zchapters")

        if chapters:
            return list(range(1, len(chapters) + 1))

        return []

    def _cleanup_update_staging(self, file_path: str | None) -> None:
        if not file_path:
            return

        staging_path = Path(file_path)
        if staging_path.parent.name.startswith(".fanficfare-update-"):
            shutil.rmtree(staging_path.parent, ignore_errors=True)

    def _update_story_metadata(self, story_id: int, raw: dict, parsed: dict) -> None:
        metadata = self._extract_metadata(raw)
        current_story = self.stories_repo.get_by_id(story_id)
        if not isinstance(current_story, dict):
            current_story = {}

        if metadata is not None:
            def retain_existing(value, field: str):
                if value is not None and value != "" and value != []:
                    return value
                return current_story.get(field)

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
                title=metadata.get("title") or parsed.get("title") or raw.get("title")
                or current_story.get("title") or "Unknown",
                author=metadata.get("author") or parsed.get("author") or raw.get("author")
                or current_story.get("author"),
                subtitle=retain_existing(metadata.get("subtitle"), "subtitle"),
                description=retain_existing(metadata.get("description"), "description"),
                publish_year=retain_existing(metadata.get("publish_year"), "publish_year"),
                language=retain_existing(metadata.get("language"), "language"),
                series=retain_existing_list("series"),
                genres=retain_existing_list("genres"),
                tags=retain_existing_list("tags"),
                source_url=parsed.get("source_url") or raw.get("url") or current_story.get("source_url"),
                story_site_id=raw.get("story_site_id") or current_story.get("story_site_id"),
            )
            return

        self.stories_repo.update_metadata(
            story_id,
            parsed.get("title") or raw.get("title") or current_story.get("title") or "Unknown",
            parsed.get("author") or raw.get("author") or current_story.get("author"),
        )

    def _extract_metadata(self, raw: dict) -> dict:
        if not raw:
            return None

        raw_metadata = raw.get("raw")
        if not isinstance(raw_metadata, dict):
            raw_metadata = {}

        def first_value(*keys):
            for source in (raw, raw_metadata):
                for key in keys:
                    value = source.get(key)
                    if value is not None and value != "":
                        return value
            return None

        title = first_value("title")
        author = first_value("author")
        subtitle = first_value("subtitle", "subtitleText")

        description = first_value("description", "summary")
        if isinstance(description, str):
            description = clean_html_description(description)

        publish_year = self._parse_publish_year(first_value("datePublished", "published", "year"))

        language = first_value("language", "langcode")

        series = self._normalize_metadata_list(first_value("series", "series_name", "series_info"))
        genres = self._normalize_metadata_list(first_value("genre", "genres"))
        tags = self._normalize_metadata_list(first_value("subject_tags", "tags", "subjects"))

        metadata = {
            "title": title,
            "author": author,
            "subtitle": subtitle,
            "description": description,
            "publish_year": publish_year,
            "language": language,
            "series": series,
            "genres": genres,
            "tags": tags,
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

    def temp_dir(self):
        self.temp_dir_path = "temp"
