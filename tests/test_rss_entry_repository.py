
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from novelcast.db.base import Base
from novelcast.db.models import RssEntry
from novelcast.db.repositories.rss_entry_repository import (
    RSS_ID,
    RSS_PROCESSED,
    RssEntryRepository,
)


def test_get_or_create_creates_unprocessed_entry():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    repo = RssEntryRepository(session_factory)

    try:
        entry = {
            "source": "royalroad",
            "guid": "https://www.royalroad.com/fiction/123/chapter/456",
            "title": "Chapter 1",
            "link": "https://www.royalroad.com/fiction/123/chapter/456",
        }

        result = repo.get_or_create(entry)

        assert result[RSS_ID] is not None
        assert result[RSS_PROCESSED] is False

        with session_factory() as db:
            assert db.scalar(
                select(func.count()).select_from(RssEntry)
            ) == 1
    finally:
        engine.dispose()


def test_get_or_create_reuses_existing_unprocessed_entry():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    repo = RssEntryRepository(session_factory)

    try:
        entry = {
            "source": "royalroad",
            "guid": "https://www.royalroad.com/fiction/123/chapter/456",
            "title": "Chapter 1",
            "link": "https://www.royalroad.com/fiction/123/chapter/456",
        }

        first = repo.get_or_create(entry)
        second = repo.get_or_create(entry)

        assert second[RSS_ID] == first[RSS_ID]
        assert second[RSS_PROCESSED] is False

        with session_factory() as db:
            assert db.scalar(
                select(func.count()).select_from(RssEntry)
            ) == 1
    finally:
        engine.dispose()


def test_get_or_create_reports_existing_processed_entry():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    repo = RssEntryRepository(session_factory)

    try:
        entry = {
            "source": "royalroad",
            "guid": "https://www.royalroad.com/fiction/123/chapter/456",
            "title": "Chapter 1",
            "link": "https://www.royalroad.com/fiction/123/chapter/456",
        }

        first = repo.get_or_create(entry)
        repo.mark_processed(first[RSS_ID])

        second = repo.get_or_create(entry)

        assert second[RSS_ID] == first[RSS_ID]
        assert second[RSS_PROCESSED] is True

        with session_factory() as db:
            assert db.scalar(
                select(func.count()).select_from(RssEntry)
            ) == 1
    finally:
        engine.dispose()
