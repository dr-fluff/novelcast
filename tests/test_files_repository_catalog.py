from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from novelcast.db.base import Base
from novelcast.db.models.chapter import Chapter, ChapterFile
from novelcast.db.models.story import Story
from novelcast.db.repositories.files_repository import FilesRepository


def test_catalog_registers_only_managed_story_files(tmp_path):
    story_dir = tmp_path / "story"
    story_dir.mkdir()
    chapter_path = story_dir / "chapter.html"
    metadata_path = story_dir / "metadata.json"
    epub_path = story_dir / "story.epub"
    conflicted_epub_path = story_dir / "story-conflicted-copy.epub"
    cover_path = story_dir / "cover.jpg"
    audio_path = story_dir / "user-audio.mp3"
    for path in (chapter_path, metadata_path, epub_path, conflicted_epub_path, cover_path, audio_path):
        path.write_bytes(b"file")

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    repo = FilesRepository(session_factory)

    try:
        with session_factory() as db:
            story = Story(
                title="Catalog test",
                source_url="https://example.com/catalog-test",
                local_path=str(story_dir),
                cover_path=str(cover_path),
            )
            db.add(story)
            db.flush()
            chapter = Chapter(
                story_id=story.id,
                chapter_number=1,
                title="Chapter 1",
                is_downloaded=True,
            )
            db.add(chapter)
            db.flush()
            db.add(
                ChapterFile(
                    chapter_id=chapter.id,
                    file_path=str(chapter_path),
                    format="html",
                    is_canonical=True,
                )
            )
            db.commit()

            story_id = story.id

        repo.catalog_existing_story_files()
        repo.catalog_existing_story_files()
        files = repo.get_for_story(story_id, str(story_dir))

        assert len(files) == 5
        assert {file["name"] for file in files} == {
            "chapter.html",
            "metadata.json",
            "story.epub",
            "story-conflicted-copy.epub",
            "cover.jpg",
        }
        assert all(file["size_bytes"] == 4 for file in files)
        assert repo.get_preferred_epub_path(story_id) == str(epub_path)
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()
