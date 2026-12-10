import logging
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from novelcast.db.models.chapter import Chapter, ChapterFile
from novelcast.db.models.story import Story
from novelcast.db.models.story_file import StoryFile
from novelcast.db.repositories.base import BaseRepository
from novelcast.utils.files import human_readable_size
from novelcast.utils.story_metadata import write_story_metadata_export

logger = logging.getLogger(__name__)

FILE_ID = "id"
FILE_CHAPTER_ID = "chapter_id"
FILE_PATH = "file_path"
FILE_FORMAT = "format"
FILE_IS_CANONICAL = "is_canonical"
FILE_CREATED_AT = "created_at"


class FilesRepository(BaseRepository):
    def get_by_id(self, file_id: int) -> dict | None:
        with self.session_no_commit() as db:
            row = db.get(ChapterFile, file_id)
            return _file_to_dict(row)

    def get_for_story(self, story_id: int, local_path: str) -> list[dict]:
        with self.session_no_commit() as db:
            rows = db.scalars(
                select(StoryFile)
                .where(StoryFile.story_id == story_id)
                .order_by(StoryFile.file_path)
            ).all()

            base_path = Path(local_path)
            files = []
            for row in rows:
                file_path = Path(row.file_path)
                try:
                    relative_path = str(file_path.relative_to(base_path))
                except ValueError:
                    relative_path = file_path.name

                size_bytes = row.size_bytes
                files.append(
                    {
                        "name": file_path.name,
                        "relative_path": relative_path,
                        "path": row.file_path,
                        "size": human_readable_size(size_bytes) if size_bytes is not None else "Unknown",
                        "size_bytes": size_bytes,
                        "modified_at": (
                            row.modified_at.replace(tzinfo=UTC).timestamp() if row.modified_at else None
                        ),
                        "type": row.format,
                        "kind": row.kind,
                    }
                )
            return files

    def get_preferred_epub_path(self, story_id: int) -> str | None:
        with self.session_no_commit() as db:
            paths = db.scalars(
                select(StoryFile.file_path)
                .where(StoryFile.story_id == story_id, StoryFile.kind == "epub")
                .order_by(StoryFile.file_path)
            ).all()
            preferred = [path for path in paths if "conflicted" not in Path(path).name.casefold()]
            return (preferred or paths)[0] if paths else None

    def register_story_file(
        self,
        story_id: int,
        file_path: str | Path,
        kind: str,
        chapter_id: int | None = None,
    ) -> None:
        path = Path(file_path)
        stat = path.stat()
        with self.session() as db:
            self._upsert(
                db,
                story_id,
                str(path),
                kind,
                path.suffix.lstrip(".").lower(),
                stat.st_size,
                datetime.fromtimestamp(stat.st_mtime, UTC).replace(tzinfo=None),
                chapter_id,
            )

    def write_metadata_export(self, story: dict) -> None:
        local_path = story.get("local_path")
        if not local_path:
            return
        path = write_story_metadata_export(story, local_path)
        self.register_story_file(story["id"], path, "metadata")

    def catalog_existing_story_files(self) -> int:
        """Register managed files already present without scanning unrelated files.

        Rows are cached by (story_id, file_path) for the whole run so the same
        path appearing twice (e.g. two chapters pointing at one file) never
        produces a second INSERT. The first occurrence wins.
        """
        registered = 0
        with self.session() as db:
            cache: dict[tuple[int, str], StoryFile] = {
                (row.story_id, row.file_path): row for row in db.scalars(select(StoryFile)).all()
            }
            seen: set[tuple[int, str]] = set()

            stories = db.scalars(select(Story)).all()
            chapter_files = db.execute(
                select(ChapterFile, Story.id)
                .join(Chapter, Chapter.id == ChapterFile.chapter_id)
                .join(Story, Story.id == Chapter.story_id)
                .order_by(ChapterFile.chapter_id, ChapterFile.id)
            ).all()

            for chapter_file, story_id in chapter_files:
                registered += self._catalog_path(
                    db,
                    cache,
                    seen,
                    story_id,
                    chapter_file.file_path,
                    "chapter",
                    chapter_file.format,
                    chapter_file.chapter_id,
                )

            for story in stories:
                if not story.local_path:
                    continue
                story_dir = Path(story.local_path)
                known_assets: list[tuple[Path, str]] = []
                metadata_path = story_dir / "metadata.json"
                if metadata_path.is_file():
                    known_assets.append((metadata_path, "metadata"))
                if story_dir.is_dir():
                    known_assets.extend((path, "epub") for path in story_dir.glob("*.epub") if path.is_file())
                cover_path = Path(story.cover_path) if story.cover_path else None
                if cover_path and cover_path.is_file():
                    known_assets.append((cover_path, "cover"))

                for path, kind in known_assets:
                    registered += self._catalog_path(
                        db,
                        cache,
                        seen,
                        story.id,
                        str(path),
                        kind,
                        path.suffix.lstrip(".").lower(),
                    )

        return registered

    def _catalog_path(
        self,
        db,
        cache: dict[tuple[int, str], StoryFile],
        seen: set[tuple[int, str]],
        story_id: int,
        file_path: str,
        kind: str,
        file_format: str,
        chapter_id: int | None = None,
    ) -> int:
        path = Path(file_path)
        key = (story_id, str(path))
        if key in seen:
            logger.warning(
                "Skipping duplicate catalog entry for story %s: %s (chapter_id=%s, kind=%s)",
                story_id,
                path,
                chapter_id,
                kind,
            )
            return 0

        try:
            stat = path.stat()
        except OSError:
            logger.warning("Could not catalog managed story file %s", path, exc_info=True)
            return 0

        seen.add(key)
        self._upsert(
            db,
            story_id,
            str(path),
            kind,
            file_format,
            stat.st_size,
            datetime.fromtimestamp(stat.st_mtime, UTC).replace(tzinfo=None),
            chapter_id,
            cache=cache,
        )
        return 1

    @staticmethod
    def _upsert(
        db,
        story_id: int,
        file_path: str,
        kind: str,
        file_format: str,
        size_bytes: int,
        modified_at: datetime,
        chapter_id: int | None,
        cache: dict[tuple[int, str], StoryFile] | None = None,
    ) -> None:
        key = (story_id, file_path)
        if cache is not None:
            row = cache.get(key)
        else:
            row = db.scalars(
                select(StoryFile).where(
                    StoryFile.story_id == story_id,
                    StoryFile.file_path == file_path,
                )
            ).first()
        if row is None:
            row = StoryFile(story_id=story_id, file_path=file_path)
            db.add(row)
            if cache is not None:
                cache[key] = row
        row.kind = kind
        row.format = file_format
        row.size_bytes = size_bytes
        row.modified_at = modified_at
        row.chapter_id = chapter_id

    def update_metadata(self, file_id: int, size: int) -> None:
        # ChapterFile doesn't have a size column yet — add when needed.
        # For now this is a no-op so existing callers don't break.
        pass


def _file_to_dict(row: ChapterFile | None) -> dict | None:
    if row is None:
        return None
    return {
        FILE_ID: row.id,
        FILE_CHAPTER_ID: row.chapter_id,
        FILE_PATH: row.file_path,
        FILE_FORMAT: row.format,
        FILE_IS_CANONICAL: row.is_canonical,
        FILE_CREATED_AT: row.created_at,
    }