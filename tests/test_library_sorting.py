from datetime import UTC, datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from novelcast.api.routes.pages.helpers import enrich_story_progress, sort_stories
from novelcast.db.base import Base
from novelcast.db.models.chapter import Chapter, ChapterFile
from novelcast.db.models.story import Story
from novelcast.db.models.story_file import StoryFile
from novelcast.db.repositories.stories_repository import StoriesRepository


def test_latest_chapter_updated_sorts_newest_first():
    stories = [
        {"id": 1, "title": "Earlier", "latest_chapter_updated_at": datetime(2026, 1, 1, tzinfo=UTC)},
        {"id": 2, "title": "Later", "latest_chapter_updated_at": datetime(2026, 2, 1, tzinfo=UTC)},
        {"id": 3, "title": "No chapters", "latest_chapter_updated_at": None},
    ]

    result = sort_stories(stories, "latest_chapter_updated")

    assert [story["id"] for story in result] == [2, 1, 3]


def test_latest_chapter_updated_can_sort_oldest_first():
    stories = [
        {"id": 1, "title": "Earlier", "latest_chapter_updated_at": datetime(2026, 1, 1, tzinfo=UTC)},
        {"id": 2, "title": "Later", "latest_chapter_updated_at": datetime(2026, 2, 1, tzinfo=UTC)},
    ]

    result = sort_stories(stories, "latest_chapter_updated", direction="asc")

    assert [story["id"] for story in result] == [1, 2]


def test_last_read_sorts_most_recently_read_first():
    stories = enrich_story_progress(
        [
            {"id": 1, "title": "Earlier", "downloaded_chapters": 1},
            {"id": 2, "title": "Later", "downloaded_chapters": 1},
            {"id": 3, "title": "Unread", "downloaded_chapters": 0},
        ],
        [
            {"story_id": 1, "furthest_chapter_number": 1, "updated_at": datetime(2026, 1, 1, tzinfo=UTC)},
            {"story_id": 2, "furthest_chapter_number": 1, "updated_at": datetime(2026, 2, 1, tzinfo=UTC)},
        ],
    )

    result = sort_stories(stories, "last_read")

    assert [story["id"] for story in result] == [2, 1, 3]


def test_latest_chapter_updated_uses_most_recently_written_chapter_file():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    repo = StoriesRepository(session_factory)

    try:
        with session_factory() as db:
            later_added = Story(
                title="Recently added chapter",
                source_url="https://example.com/recent",
                story_site_id="recent",
            )
            higher_chapter_number = Story(
                title="Higher chapter number",
                source_url="https://example.com/higher",
                story_site_id="higher",
            )
            db.add_all([later_added, higher_chapter_number])
            db.flush()
            db.add_all(
                [
                    Chapter(
                        story_id=later_added.id,
                        chapter_number=10,
                        title="Older chapter",
                        created_at=datetime(2026, 1, 1),
                        is_downloaded=True,
                    ),
                    Chapter(
                        story_id=later_added.id,
                        chapter_number=11,
                        title="Highest chapter number",
                        created_at=datetime(2026, 1, 1),
                        is_downloaded=True,
                    ),
                    Chapter(
                        story_id=higher_chapter_number.id,
                        chapter_number=12,
                        title="Newest chapter number",
                        created_at=datetime(2026, 1, 15),
                        is_downloaded=True,
                    ),
                ]
            )
            db.flush()
            db.add_all(
                [
                    ChapterFile(
                        chapter_id=chapter.id,
                        file_path=f"/tmp/{chapter.title}.html",
                        format="html",
                        is_canonical=True,
                        created_at=file_created_at,
                    )
                    for chapter, file_created_at in zip(
                        db.query(Chapter).order_by(Chapter.id).all(),
                        [
                            datetime(2026, 1, 1),
                            datetime(2026, 2, 1),
                            datetime(2026, 1, 15),
                        ],
                    )
                ]
            )
            db.add_all(
                [
                    StoryFile(
                        story_id=chapter.story_id,
                        chapter_id=chapter.id,
                        file_path=f"/tmp/{chapter.title}.html",
                        kind="chapter",
                        format="html",
                        modified_at=file_created_at,
                    )
                    for chapter, file_created_at in zip(
                        db.query(Chapter).order_by(Chapter.id).all(),
                        [
                            datetime(2026, 1, 1),
                            datetime(2026, 2, 1),
                            datetime(2026, 1, 15),
                        ],
                    )
                ]
            )
            db.commit()

        stories = repo.get_all()
        sorted_stories = sort_stories(stories, "latest_chapter_updated")

        assert sorted_stories[0]["title"] == "Recently added chapter"
        assert sorted_stories[0]["chapter"] == "Highest chapter number"
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_latest_chapter_updated_uses_database_catalog_modification_time():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    repo = StoriesRepository(session_factory)
    try:
        with session_factory() as db:
            primal_hunter = Story(
                title="The Primal Hunter",
                source_url="https://example.com/primal",
                story_site_id="primal",
            )
            the_108 = Story(
                title="The 108",
                source_url="https://example.com/108",
                story_site_id="the-108",
            )
            db.add_all([primal_hunter, the_108])
            db.flush()

            chapters = [
                Chapter(
                    story_id=primal_hunter.id,
                    chapter_number=1438,
                    title="Chapter 1438",
                    created_at=datetime(2026, 11, 28),
                    is_downloaded=True,
                ),
                Chapter(
                    story_id=the_108.id,
                    chapter_number=108,
                    title="Chapter 108",
                    created_at=datetime(2026, 12, 8),
                    is_downloaded=True,
                ),
            ]
            db.add_all(chapters)
            db.flush()

            db.add_all(
                [
                    ChapterFile(
                        chapter_id=chapter.id,
                        file_path=f"/tmp/{name}",
                        format="html",
                        is_canonical=True,
                        created_at=datetime(2026, 11, 28),
                    )
                    for chapter, name in (
                        (chapters[0], "primal.html"),
                        (chapters[1], "the-108.html"),
                    )
                ]
            )
            db.add_all(
                [
                    StoryFile(
                        story_id=chapter.story_id,
                        chapter_id=chapter.id,
                        file_path=f"/tmp/{name}",
                        kind="chapter",
                        format="html",
                        modified_at=modified_at,
                    )
                    for chapter, name, modified_at in (
                        (chapters[0], "primal.html", datetime(2026, 12, 8)),
                        (chapters[1], "the-108.html", datetime(2026, 12, 7)),
                    )
                ]
            )
            db.commit()

        stories = sort_stories(repo.get_all(), "latest_chapter_updated")

        assert stories[0]["title"] == "The Primal Hunter"
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()
