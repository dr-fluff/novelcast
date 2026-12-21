# novelcast/services/story_service.py

import logging
import re
from pathlib import Path
from urllib.parse import quote

from novelcast.db.models import Story
from novelcast.db.repositories import AuthorRepository
from novelcast.db.repositories.stories_repository import PATREON_CHAPTER_REGEX_SETTING
from novelcast.utils.url import get_site_from_url

logger = logging.getLogger(__name__)


_UNSET = object()


class StoryService:
    def __init__(self, repo, author_repo: AuthorRepository | None = None, files_repo=None):
        self.repo = repo
        self.author_repo = author_repo
        self.files_repo = files_repo

    # ── path helper ────────────────────────────────────────────────────────

    def _resolve_path(self, path_str: str) -> Path:
        path = Path(path_str)
        if path.is_absolute():
            return path
        candidate = Path.cwd() / path
        if candidate.exists():
            return candidate
        project_root = Path(__file__).resolve().parents[3]
        candidate = project_root / path
        if candidate.exists():
            return candidate
        return path

    def _cover_url(self, cover_path: str | None) -> str | None:
        if not cover_path:
            return None
        if cover_path.startswith(("http://", "https://", "/static/")):
            return cover_path
        return f"/covers?path={quote(cover_path)}"

    def _parse_comma_separated(self, raw: str | None) -> list[str]:
        if not raw:
            return []
        return [item.strip() for item in re.split(r"[;,]", raw) if item.strip()]

    def _sync_story_authors(self, story_id: int, author_names: list[str]) -> None:
        if not self.author_repo:
            return

        existing = self.author_repo.get_for_story(story_id)
        requested = [name for name in author_names if name]

        for name in requested:
            author_id = self.author_repo.get_or_create(name)
            self.author_repo.link_to_story(author_id, story_id)

        for existing_author in existing:
            if existing_author["name"] not in requested:
                self.author_repo.unlink_from_story(existing_author["id"], story_id)

    # ── story reads ────────────────────────────────────────────────────────

    def get_all_stories(self):
        return self.repo.get_all()

    def restore_local_cover_paths(self) -> int:
        return self.repo.restore_local_cover_paths()

    def get_story(self, story_id: int):
        data = self.repo.get_by_id(story_id)
        if not data:
            return None

        # resolve cover URL for templates
        data["cover_url"] = self._cover_url(data.get("cover_path"))
        return data

    def get_story_files(self, story_id: int) -> list[dict]:
        story = self.get_story(story_id)
        if not story or not self.files_repo:
            return []

        local_path = story.get("local_path")
        if not local_path:
            return []

        return self.files_repo.get_for_story(story_id, local_path)

    def get_by_url(self, url: str):
        return self.repo.get_by_url(url)

    # ── story writes ───────────────────────────────────────────────────────

    def create_story(self, title, author=None, url=None):
        return self.repo.create(title, author, url)

    def delete_story(self, story_id: int):
        story = self.get_story(story_id)
        if not story:
            return False

        title = story.get("title") or "Unknown"

        local_path = story.get("local_path")
        if local_path:
            path = self._resolve_path(local_path)
            if path.is_dir():
                import shutil

                shutil.rmtree(path, ignore_errors=True)
            elif path.exists():
                path.unlink()

        for file_path in self.repo.get_chapter_file_paths(story_id):
            path = self._resolve_path(file_path)
            if path.exists():
                path.unlink()

        cover_path = story.get("cover_path")
        if cover_path and not cover_path.startswith(("http://", "https://", "/static/")):
            cover_file = self._resolve_path(cover_path)
            if cover_file.exists():
                cover_file.unlink()

        self.repo.delete_with_relations(story_id)

        telegram = getattr(self, "telegram", None)
        if telegram:
            telegram.notify_story_deleted(title)

        return True

    def update_story_cover(self, story_id: int, cover_path: str | None) -> None:
        self.repo.update_cover(story_id, cover_path)
        if self.files_repo and cover_path and not cover_path.startswith(("http://", "https://", "/static/")):
            self.files_repo.register_story_file(story_id, cover_path, "cover")

    def update_story_metadata(
        self,
        story_id: int,
        title: str,
        author: str | None,
        subtitle: str | None = None,
        description: str | None = None,
        publish_year: int | None = None,
        language: str | None = None,
        series: list[str] | None = None,
        genres: list[str] | None = None,
        tags: list[str] | None = None,
        source_url: str | None = None,
        auto_update: bool | None = None,
        telegram_notifications: bool | None = None,
        hide_author_notes: bool | None = None,
        chapter_regex=_UNSET,
    ) -> dict | None:
        if chapter_regex is not _UNSET:
            chapter_regex = self._validated_chapter_regex(story_id, chapter_regex)

        updated = self.repo.update_full_metadata(
            story_id=story_id,
            title=title,
            author=author,
            subtitle=subtitle,
            description=description,
            publish_year=publish_year,
            language=language,
            series=series,
            genres=genres,
            tags=tags,
            source_url=source_url,
            is_user_edit=True,
        )
        if updated and self.files_repo:
            self.files_repo.write_metadata_export(updated)
        if updated and self.author_repo and author is not None:
            names = self._parse_comma_separated(author)
            self._sync_story_authors(story_id, names)
        if updated and auto_update is not None:
            self.repo.set_story_setting(
                story_id,
                "auto_update",
                "1" if bool(auto_update) else "0",
                category="story",
                type="bool",
            )
        if updated and telegram_notifications is not None:
            self.repo.set_story_setting(
                story_id,
                "telegram_notifications",
                "1" if bool(telegram_notifications) else "0",
                category="story",
                type="bool",
            )
        if updated and hide_author_notes is not None:
            self.repo.set_story_setting(
                story_id,
                "hide_author_notes",
                "1" if bool(hide_author_notes) else "0",
                category="story",
                type="bool",
            )
        if updated and chapter_regex is not _UNSET:
            if chapter_regex:
                self.repo.set_story_setting(story_id, PATREON_CHAPTER_REGEX_SETTING, chapter_regex)
            else:
                self.repo.delete_story_setting(story_id, PATREON_CHAPTER_REGEX_SETTING)
            updated = self.repo.get_by_id(story_id)
        return updated

    def _validated_chapter_regex(self, story_id: int, chapter_regex: str | None) -> str | None:
        """The Patreon chapter title filter to save, or None to clear it.

        Raises ValueError for a filter that is not a valid regex or for a
        story that does not come from Patreon.
        """
        story = self.repo.get_by_id(story_id) or {}
        if not story.get("is_patreon"):
            raise ValueError("The chapter title filter only applies to Patreon stories")

        chapter_regex = (chapter_regex or "").strip()
        if chapter_regex:
            try:
                re.compile(chapter_regex)
            except re.error as e:
                raise ValueError(f"Invalid chapter title filter: {e}") from e
        return chapter_regex or None

    # ── author reads ───────────────────────────────────────────────────────

    def get_stories_by_site(self, site: str) -> list[dict]:
        stories = self.repo.get_all()

        return [story for story in stories if get_site_from_url(story.get("source_url")) == site]

    def get_auto_update_stories_by_site(self, site: str) -> list[dict]:
        """Same as get_stories_by_site, but restricted to stories with the
        auto_update story setting enabled. Used by RSS readers so stories
        the user hasn't opted into auto-updating aren't polled/downloaded."""
        return [story for story in self.get_stories_by_site(site) if story.get("auto_update")]

    def get_story_by_site_id(self, site: str, site_id: str | None) -> dict | None:
        """Find a story by its external site + site_id (e.g. RoyalRoad's
        numeric fiction id), matching Story.story_site_id."""
        if not site_id:
            return None

        for story in self.get_stories_by_site(site):
            if str(story.get("story_site_id")) == str(site_id):
                return story

        return None

    def get_all_authors(self, query: str = "", sort: str = "name") -> list[dict]:
        if not self.author_repo:
            return []

        authors = self.author_repo.get_all_with_stats()

        if query:
            q = query.lower()
            authors = [a for a in authors if q in a["name"].lower()]

        if sort == "stories":
            authors = sorted(authors, key=lambda a: a["story_count"], reverse=True)
        elif sort == "updated":
            authors = sorted(authors, key=lambda a: a["last_updated"] or "", reverse=True)
        elif sort == "added":
            authors = sorted(authors, key=lambda a: a["first_story_at"] or "", reverse=True)
        else:
            authors = sorted(authors, key=lambda a: a["name"].lower())

        # resolve picture URLs
        for a in authors:
            a["picture_url"] = self._cover_url(a.get("picture_path"))

        return authors

    def get_author(self, author_id: int) -> dict | None:
        if not self.author_repo:
            return None
        data = self.author_repo.get_by_id(author_id)
        if not data:
            return None

        data["picture_url"] = self._cover_url(data.get("picture_path"))

        for s in data.get("stories", []):
            s["cover_url"] = self._cover_url(s.get("cover_path"))

        return data

    def get_story_authors(self, story_id: int) -> list[dict]:
        if not self.author_repo:
            return []
        return self.author_repo.get_for_story(story_id)

    def find_author_collision(self, name: str, exclude_id: int | None = None) -> dict | None:
        if not self.author_repo:
            return None
        return self.author_repo.find_collision(name, exclude_id=exclude_id)

    def find_duplicate_author_groups(self) -> list[list[dict]]:
        if not self.author_repo:
            return []
        return self.author_repo.find_duplicate_groups()

    # ── author writes ──────────────────────────────────────────────────────

    def update_author(
        self,
        author_id: int,
        name: str,
        bio: str | None = None,
        picture_path: str | None = None,
        links: list[dict] | None = None,
        force: bool = False,
    ) -> dict | None:
        """
        Returns the updated author dict, or None if author_id doesn't exist,
        or {"conflict": <other author dict>} if `name` collides with another
        author and force=False. On conflict, nothing is written (including
        links) so the caller can prompt the user and retry with force=True
        or call merge_authors() instead.
        """
        if not self.author_repo:
            return None
        updated = self.author_repo.update(author_id, name, bio, picture_path=picture_path, force=force)
        if updated is None:
            return None
        if "conflict" in updated:
            return updated
        if links is not None:
            self.author_repo.set_links(author_id, links)
        return updated

    def delete_author(self, author_id: int) -> bool:
        if not self.author_repo:
            return False
        return self.author_repo.delete(author_id)

    def merge_authors(self, primary_id: int, duplicate_ids: list[int]) -> dict | None:
        if not self.author_repo:
            return None
        return self.author_repo.merge(primary_id, duplicate_ids)

    def set_author_links(self, author_id: int, links: list[dict]) -> list[dict]:
        if not self.author_repo:
            return []
        return self.author_repo.set_links(author_id, links)

    def set_author_picture(self, author_id: int, picture_path: str) -> dict | None:
        if not self.author_repo:
            return None
        return self.author_repo.set_picture_path(author_id, picture_path)

    # In novelcast/repositories/story_repository.py

    def count_pending_syncs(self) -> int:

        from sqlalchemy import func

        return (
            self._db.query(func.count(Story.id))
            .filter(Story.sync_status == "pending")  # adjust field/value
            .scalar()
            or 0
        )