# novelcast/tests/test_chapters_repository_renumber.py
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from novelcast.db.base import Base
from novelcast.db.models.chapter import Chapter, ChapterFile
from novelcast.db.models.story import Story
from novelcast.db.repositories.chapters_repository import ChaptersRepository


def _repository_with_chapters(titles):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    repo = ChaptersRepository(Session)

    with Session() as db:
        story = Story(title="Story", story_site_id="story-1", source_url="https://www.patreon.com/x")
        db.add(story)
        db.commit()
        story_id = story.id

    ids = []
    for number, title in enumerate(titles, start=1):
        chapter_id = repo.upsert(
            story_id,
            number,
            title,
            f"https://www.patreon.com/x#chapter-{number}",
            f"/data/chapter_{number}.html",
            1,
        )
        ids.append(chapter_id)
    return Session, repo, story_id, ids


def test_renumber_swaps_chapters_and_keeps_ids_files_and_urls_in_step():
    Session, repo, story_id, ids = _repository_with_chapters(["A", "B", "C"])

    repo.renumber(story_id, {ids[0]: 3, ids[1]: 1, ids[2]: 2})

    with Session() as db:
        rows = db.scalars(select(Chapter).where(Chapter.story_id == story_id).order_by(Chapter.chapter_number)).all()
        assert [(row.chapter_number, row.title, row.url, row.id) for row in rows] == [
            (1, "B", "https://www.patreon.com/x#chapter-1", ids[1]),
            (2, "C", "https://www.patreon.com/x#chapter-2", ids[2]),
            (3, "A", "https://www.patreon.com/x#chapter-3", ids[0]),
        ]
        files = {file.chapter_id: file.file_path for file in db.scalars(select(ChapterFile)).all()}
        assert files[ids[0]] == "/data/chapter_1.html"
        assert files[ids[1]] == "/data/chapter_2.html"


def test_renumber_leaves_other_chapters_and_non_generated_urls_alone():
    Session, repo, story_id, ids = _repository_with_chapters(["A", "B", "C"])
    with Session() as db:
        chapter = db.get(Chapter, ids[0])
        chapter.url = "https://www.patreon.com/posts/real-post-123"
        db.commit()

    repo.renumber(story_id, {ids[0]: 9})

    with Session() as db:
        rows = {row.title: row for row in db.scalars(select(Chapter)).all()}
        assert rows["A"].chapter_number == 9
        assert rows["A"].url == "https://www.patreon.com/posts/real-post-123"
        assert (rows["B"].chapter_number, rows["B"].url) == (2, "https://www.patreon.com/x#chapter-2")