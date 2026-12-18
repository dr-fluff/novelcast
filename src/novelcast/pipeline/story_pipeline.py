# novelcast/pipeline/story_pipeline.py

import logging
import re
import shutil
from pathlib import Path

from novelcast.utils.story_metadata import write_story_metadata_export

logger = logging.getLogger(__name__)


class StoryPipeline:
    """
    Pure persistence layer.

    Responsibility:
    - write chapters to disk
    - store metadata in DB
    - update stats

    NO:
    - fetching
    - parsing
    - downloading
    - business logic
    """

    def __init__(self, stories_repo, chapters_repo, file_utils, epub_parser=None, files_repo=None):
        self.stories_repo = stories_repo
        self.chapters_repo = chapters_repo
        self.file_utils = file_utils
        self.epub_parser = epub_parser  # optional; used by integrity_check
        self.files_repo = files_repo

    # ─────────────────────────────
    # STORY CONTENT PERSISTENCE
    # ─────────────────────────────
    def persist(self, story_id: int, story: dict) -> None:
        """
        story_id must already exist. The service layer owns story creation.
        story must already be fully parsed.
        """

        reserved_paths = self.stories_repo.get_existing_local_paths(exclude_story_id=story_id)
        preferred_path = (self.stories_repo.get_by_id(story_id) or {}).get("local_path")
        base_dir = self.file_utils.story_dir(
            story.get("author"),
            story.get("title"),
            reserved_paths=reserved_paths,
            preferred_path=preferred_path,
        )

        cover_path = self.refresh_cover(story_id, base_dir, story.get("cover_image"))

        epub_source_path = story.get("source_file_path")
        if epub_source_path:
            self._move_epub(story_id, epub_source_path, base_dir)

        self.stories_repo.update_paths(
            story_id,
            str(base_dir),
            str(cover_path) if cover_path else None,
        )

        existing_by_number = {
            ch["chapter_number"]: ch
            for ch in self.chapters_repo.get_by_story(story_id)
        }
        chapter_numbers = []

        for ch in story.get("chapters", []):
            chapter_numbers.append(
                self._persist_chapter(
                    story_id,
                    base_dir,
                    story,
                    ch,
                    existing=existing_by_number.get(ch["number"]),
                )
            )

        self._write_metadata_json(story_id, base_dir)
        self._update_stats(story_id, chapter_numbers)

        try:
            size_bytes = self.file_utils.dir_size(base_dir)
            self.stories_repo.set_story_setting(story_id, "computed.size", str(int(size_bytes)))
        except Exception:
            logger.exception("Failed to update story size setting")

    def get_story_by_url(self, url: str):
        return self.stories_repo.get_by_url(url)

    def get_local_epub_path(self, story_id: int) -> Path | None:
        if not self.files_repo:
            return None
        path = self.files_repo.get_preferred_epub_path(story_id)
        return Path(path) if path else None

    def write_metadata_file(self, story_id: int) -> None:
        story = self.stories_repo.get_by_id(story_id)
        if story and story.get("local_path"):
            self._write_metadata_json(story_id, Path(story["local_path"]))

    # ─────────────────────────────
    # APPEND CHAPTERS ONLY
    # ─────────────────────────────
    def append_new_chapters(self, story_id: int, story: dict):
        existing_story = self.stories_repo.get_by_id(story_id) or {}
        local_path = existing_story.get("local_path")
        base_dir = (
            Path(local_path)
            if local_path
            else self.file_utils.story_dir(
                story.get("author"),
                story.get("title"),
            )
        )

        # Updated EPUBs can carry a replacement cover even when the existing
        # chapters are unchanged. Refresh source-managed covers alongside the
        # chapter sync; manually selected covers are left untouched.
        self.refresh_cover(story_id, base_dir, story.get("cover_image"))

        epub_source_path = story.get("source_file_path")
        if epub_source_path:
            self._move_epub(story_id, epub_source_path, base_dir)

        existing = self.chapters_repo.get_chapter_numbers(story_id)
        restored_chapters = self._restore_missing_chapter_files(story_id, base_dir, story)
        existing_by_number = {
            chapter["chapter_number"]: chapter
            for chapter in self.chapters_repo.get_by_story(story_id)
        }
        new_chapters = []
        online_numbers = []

        for ch in story.get("chapters", []):
            online_numbers.append(ch["number"])

            current = existing_by_number.get(ch["number"])
            if ch["number"] in existing:
                if current is None:
                    continue

                if (current.get("title") or "").strip().casefold() == (
                    ch.get("title") or ""
                ).strip().casefold():
                    continue

                # Update metadata without replacing archived HTML.
                self._persist_chapter(
                    story_id, base_dir, story, ch, existing=current
                )
                existing_by_number[ch["number"]] = {
                    **current,
                    "title": ch.get("title"),
                }
                continue

            self._persist_chapter(story_id, base_dir, story, ch)
            new_chapters.append(ch["number"])
            existing.add(ch["number"])
            existing_by_number[ch["number"]] = {
                "chapter_number": ch["number"],
                "title": ch.get("title"),
            }

        self._write_metadata_json(story_id, base_dir)
        self._update_append_stats(
            story_id,
            online_numbers,
            existing_story.get("latest_online_chapter"),
            existing_story.get("online_chapters"),
            existing_story.get("latest_downloaded_chapter"),
        )

        try:
            size_bytes = self.file_utils.dir_size(base_dir)
            self.stories_repo.set_story_setting(story_id, "computed.size", str(int(size_bytes)))
        except Exception:
            logger.exception("Failed to update story size setting")

        return sorted(set(new_chapters + restored_chapters))

    # ─────────────────────────────
    # INTEGRITY CHECK
    # ─────────────────────────────
    def integrity_check(self, story_id: int) -> dict:
        """
        Verify all chapter HTML files recorded in the DB exist on disk.

        If files are missing:
        - If a local EPUB is found: re-extract missing chapters from it.
        - If no EPUB is found: signal needs_redownload=True to the caller.

        The DB chapter records are the source of truth — the EPUB may contain
        more items than were originally selected, so we only restore chapters
        that exist in the DB.

        Returns:
            {
                "ok": bool,
                "missing": [int],        # chapter numbers missing from disk
                "restored": [int],       # successfully restored from EPUB
                "not_in_epub": [int],    # missing and not found in EPUB
                "needs_redownload": bool,
            }
        """
        result = {
            "ok": True,
            "missing": [],
            "restored": [],
            "not_in_epub": [],
            "needs_redownload": False,
        }

        story = self.stories_repo.get_by_id(story_id)
        if not story:
            logger.warning("integrity_check: story %s not found", story_id)
            return result

        chapters = self.chapters_repo.get_by_story(story_id)
        if not chapters:
            return result

        # Find which chapter files are missing from disk
        missing = []
        for ch in chapters:
            file_path = ch.get("file_path")
            if not file_path or not Path(file_path).is_file():
                missing.append(ch["chapter_number"])

        if not missing:
            return result  # all good

        result["ok"] = False
        result["missing"] = sorted(missing)
        logger.info(
            "integrity_check: story %s missing %d chapter file(s): %s",
            story_id,
            len(missing),
            missing,
        )

        # Look for a local EPUB to restore from
        local_path = story.get("local_path")
        epub_path = self.get_local_epub_path(story_id)

        if not epub_path:
            logger.warning(
                "integrity_check: story %s has missing files but no local EPUB found — needs redownload",
                story_id,
            )
            result["needs_redownload"] = True
            return result

        if not self.epub_parser:
            logger.error(
                "integrity_check: epub_parser not available on pipeline — cannot restore story %s",
                story_id,
            )
            result["needs_redownload"] = True
            return result

        # Parse the EPUB and build a map of chapter_number → chapter dict
        try:
            epub_chapters = self.epub_parser.extract(epub_path)
        except Exception:
            logger.exception("integrity_check: failed to parse EPUB %s", epub_path)
            result["needs_redownload"] = True
            return result

        epub_map = {ch["number"]: ch for ch in epub_chapters}

        # Build a lookup of DB chapter records by number
        chapter_db_map = {ch["chapter_number"]: ch for ch in chapters}

        base_dir = Path(local_path)

        # Rebuild a minimal story dict for _persist_chapter
        story_ctx = {
            "source_url": story.get("source_url", ""),
            "author": story.get("author", ""),
            "title": story.get("title", ""),
        }

        missing_set = set(missing)
        restored = []
        not_in_epub = []

        for chapter_number in sorted(missing_set):
            epub_ch = epub_map.get(chapter_number)
            if not epub_ch:
                logger.warning(
                    "integrity_check: chapter %s not found in EPUB for story %s (may have been removed from site)",
                    chapter_number,
                    story_id,
                )
                not_in_epub.append(chapter_number)
                continue

            # Use the DB title if available (user may have edited it)
            db_record = chapter_db_map.get(chapter_number)
            if db_record and db_record.get("title"):
                epub_ch = dict(epub_ch)
                epub_ch["title"] = db_record["title"]

            try:
                self._persist_chapter(
                    story_id,
                    base_dir,
                    story_ctx,
                    epub_ch,
                    existing=db_record,
                )
                restored.append(chapter_number)
                logger.info(
                    "integrity_check: restored chapter %s for story %s",
                    chapter_number,
                    story_id,
                )
            except Exception:
                logger.exception(
                    "integrity_check: failed to restore chapter %s for story %s",
                    chapter_number,
                    story_id,
                )
                not_in_epub.append(chapter_number)

        result["restored"] = sorted(restored)
        result["not_in_epub"] = sorted(not_in_epub)
        result["ok"] = len(not_in_epub) == 0 and not result["needs_redownload"]

        # Update size after restoration
        try:
            size_bytes = self.file_utils.dir_size(base_dir)
            self.stories_repo.set_story_setting(story_id, "computed.size", str(int(size_bytes)))
        except Exception:
            pass

        return result

    # ─────────────────────────────
    # INTERNAL HELPERS
    # ─────────────────────────────
    def _persist_chapter(
        self,
        story_id,
        base_dir: Path,
        story: dict,
        ch: dict,
        existing: dict | None = None,
    ) -> int:
        num = ch["number"]

        # Keep the original URL when restoring from an EPUB.
        chapter_url = ch.get("url") or (existing or {}).get("url")
        if not chapter_url:
            story_url = story.get("source_url") or story.get("url") or ""
            chapter_url = f"{story_url}#chapter-{num}" if story_url else None

        # Existing HTML is an archive: update metadata, never its contents.
        existing_path = (existing or {}).get("file_path")
        if existing_path and Path(existing_path).is_file():
            self.chapters_repo.upsert(
                story_id,
                num,
                ch.get("title"),
                chapter_url,
                None,
                1,
                ch.get("label_number"),
            )
            return num

        safe_title = self.file_utils.safe(ch.get("title") or "")
        safe_title = re.sub(r"[^\w.-]+", "_", safe_title)
        safe_title = safe_title.strip("._-")[:100] or "untitled"

        filename = f"chapter_{num}_{safe_title}.html"
        path = base_dir / filename
        suffix = 2
        while path.exists():
            filename = f"chapter_{num}_{safe_title}_{suffix}.html"
            path = base_dir / filename
            suffix += 1

        path = self.file_utils.write_chapter(
            base_dir,
            filename,
            ch["content"],
        )

        if not chapter_url:
            chapter_url = path.as_uri()

        chapter_id = self.chapters_repo.upsert(
            story_id,
            num,
            ch.get("title"),
            chapter_url,
            str(path),
            1,
            ch.get("label_number"),
        )
        if self.files_repo:
            self.files_repo.register_story_file(
                story_id, path, "chapter", chapter_id=chapter_id
            )

        return num

    def _restore_missing_chapter_files(self, story_id: int, base_dir: Path, story: dict) -> list[int]:
        chapters = self.chapters_repo.get_by_story(story_id)
        if not chapters:
            return []

        chapter_map = {ch["chapter_number"]: ch for ch in chapters}
        restored = []

        for ch in story.get("chapters", []):
            existing = chapter_map.get(ch["number"])
            if not existing:
                continue

            file_path = existing.get("file_path")
            if file_path and Path(file_path).is_file():
                continue

            self._persist_chapter(
                story_id, base_dir, story, ch, existing=existing
            )
            restored.append(ch["number"])

        return restored

    def _write_metadata_json(self, story_id: int, base_dir: Path) -> None:
        story = self.stories_repo.get_by_id(story_id)
        if not story:
            return

        try:
            metadata_path = write_story_metadata_export(story, base_dir)
            if self.files_repo:
                self.files_repo.register_story_file(story_id, metadata_path, "metadata")
        except Exception:
            logger.exception("Failed to write metadata.json")
            raise

    def _update_stats(self, story_id: int, chapter_numbers: list[int]):
        total = len(chapter_numbers)
        latest = max(chapter_numbers) if chapter_numbers else None

        self.stories_repo.update_chapter_stats(
            story_id,
            total,
            total,
            latest,
            total,
            total,
        )

    def _update_append_stats(
        self,
        story_id: int,
        online_numbers: list[int],
        previous_latest_online: int | None = None,
        previous_online_count: int | None = None,
        previous_latest_downloaded: int | None = None,
    ):
        downloaded = self.chapters_repo.get_downloaded_numbers(story_id)
        total_local = len(self.chapters_repo.get_chapter_numbers(story_id))
        current_downloaded = downloaded.intersection(online_numbers)
        latest_online = max(online_numbers) if online_numbers else None
        if previous_latest_online is not None:
            latest_online = max(latest_online or 0, previous_latest_online)
        online_count = max(len(online_numbers), previous_online_count or 0)
        latest_downloaded = max(current_downloaded) if current_downloaded else None
        if previous_latest_downloaded is not None:
            latest_downloaded = max(latest_downloaded or 0, previous_latest_downloaded)

        self.stories_repo.update_chapter_stats(
            story_id,
            max(total_local, online_count),
            len(downloaded),
            latest_downloaded,
            latest_online,
            online_count,
        )

    def _move_epub(self, story_id: int, source_path: str, base_dir: Path):
        source = Path(source_path)
        if not source.exists():
            logger.error(
                "Expected downloaded epub not found — file may have been "
                "written to the wrong location (cwd mismatch): %s",
                source,
            )
            return
        dest = base_dir / self.file_utils.safe(source.name)
        shutil.move(str(source), str(dest))
        logger.info("Moved epub %s -> %s", source, dest)
        if self.files_repo:
            self.files_repo.register_story_file(story_id, dest, "epub")

    def _write_cover(self, base_dir: Path, cover_bytes: bytes | None):
        if not cover_bytes:
            return None

        cover_path = base_dir / "cover.jpg"

        try:
            with open(cover_path, "wb") as f:
                f.write(cover_bytes)
            return str(cover_path)
        except Exception as e:
            logger.warning("Failed to write cover: %s", e)
            return None

    def refresh_cover(self, story_id: int, base_dir: Path, cover_bytes: bytes | None) -> str | None:
        """Replace a source-managed cover only when its image has changed.

        Covers uploaded or linked by a person are deliberately not overwritten
        by a later source update.  A source-managed cover always lives beside
        the story as ``cover.jpg``.
        """
        if not cover_bytes:
            return None

        cover_path = base_dir / "cover.jpg"
        story = self.stories_repo.get_by_id(story_id) or {}
        current_path = story.get("cover_path")
        if current_path:
            try:
                if Path(current_path).resolve() != cover_path.resolve():
                    logger.debug("Keeping manually selected cover for story %s", story_id)
                    return None
            except OSError:
                return None

        try:
            if cover_path.read_bytes() == cover_bytes:
                if self.files_repo:
                    self.files_repo.register_story_file(story_id, cover_path, "cover")
                return str(cover_path)
        except FileNotFoundError:
            pass
        except OSError:
            logger.warning("Could not read existing cover for story %s", story_id, exc_info=True)

        saved_path = self._write_cover(base_dir, cover_bytes)
        if saved_path:
            self.stories_repo.update_cover(story_id, saved_path)
            if self.files_repo:
                self.files_repo.register_story_file(story_id, saved_path, "cover")
        return saved_path
