
from datetime import datetime, timezone
from unittest.mock import Mock

from novelcast.db.repositories.rss_entry_repository import (
    RSS_ID,
    RSS_PROCESSED,
)
from novelcast.services.rss_service import RssService


def make_service():
    settings = Mock()
    story_service = Mock()
    download_service = Mock()
    rss_repo = Mock()
    chapter_filter = None

    service = RssService(
        settings=settings,
        story_service=story_service,
        download_service=download_service,
        rss_repo=rss_repo,
        chapter_filter=chapter_filter,
    )

    return service, story_service, download_service, rss_repo


def make_entry(guid="https://example.com/chapter/1"):
    return {
        "source": "royalroad",
        "guid": guid,
        "title": "Chapter 1",
        "link": guid,
        "published": datetime(2026, 12, 18, tzinfo=timezone.utc),
        "story_site_id": "123",
    }


def setup_unprocessed_entry(rss_repo, entry_id=1):
    rss_repo.get_or_create.return_value = {
        RSS_ID: entry_id,
        RSS_PROCESSED: False,
    }


def test_failed_download_leaves_rss_entry_unprocessed():
    service, story_service, download_service, rss_repo = make_service()
    entry = make_entry()
    story = {"id": 10, "title": "Test Story", "last_updated": None}

    setup_unprocessed_entry(rss_repo)
    story_service.get_story_by_site_id.return_value = story
    download_service.update_story.side_effect = RuntimeError("Download failed")

    service.process_entries([entry])

    download_service.update_story.assert_called_once_with(story)
    rss_repo.mark_processed.assert_not_called()


def test_skipped_download_leaves_rss_entry_unprocessed():
    service, story_service, download_service, rss_repo = make_service()
    entry = make_entry()
    story = {"id": 10, "title": "Test Story", "last_updated": None}

    setup_unprocessed_entry(rss_repo)
    story_service.get_story_by_site_id.return_value = story
    download_service.update_story.return_value = {"skipped": True}

    service.process_entries([entry])

    download_service.update_story.assert_called_once_with(story)
    rss_repo.mark_processed.assert_not_called()


def test_successful_download_marks_rss_entry_processed():
    service, story_service, download_service, rss_repo = make_service()
    entry = make_entry()
    story = {"id": 10, "title": "Test Story", "last_updated": None}

    setup_unprocessed_entry(rss_repo)
    story_service.get_story_by_site_id.return_value = story
    download_service.update_story.return_value = {"new_chapters": 1}

    service.process_entries([entry])

    rss_repo.mark_processed.assert_called_once_with(1)


def test_successful_noop_marks_rss_entry_processed():
    service, story_service, download_service, rss_repo = make_service()
    entry = make_entry()
    story = {"id": 10, "title": "Test Story", "last_updated": None}

    setup_unprocessed_entry(rss_repo)
    story_service.get_story_by_site_id.return_value = story
    download_service.update_story.return_value = {
        "new_chapters": 0,
        "up_to_date": True,
    }

    service.process_entries([entry])

    rss_repo.mark_processed.assert_called_once_with(1)


def test_missing_story_leaves_rss_entry_unprocessed():
    service, story_service, download_service, rss_repo = make_service()
    entry = make_entry()

    setup_unprocessed_entry(rss_repo)
    story_service.get_story_by_site_id.return_value = None

    service.process_entries([entry])

    download_service.update_story.assert_not_called()
    rss_repo.mark_processed.assert_not_called()


def test_duplicate_guid_in_same_poll_is_processed_once():
    service, story_service, download_service, rss_repo = make_service()
    entry = make_entry()
    story = {"id": 10, "title": "Test Story", "last_updated": None}

    setup_unprocessed_entry(rss_repo)
    story_service.get_story_by_site_id.return_value = story
    download_service.update_story.return_value = {"new_chapters": 0}

    service.process_entries([entry, entry.copy()])

    rss_repo.get_or_create.assert_called_once_with(entry)
    download_service.update_story.assert_called_once_with(story)
    rss_repo.mark_processed.assert_called_once_with(1)


def test_already_processed_entry_is_not_downloaded():
    service, story_service, download_service, rss_repo = make_service()
    entry = make_entry()

    rss_repo.get_or_create.return_value = {
        RSS_ID: 1,
        RSS_PROCESSED: True,
    }

    service.process_entries([entry])

    story_service.get_story_by_site_id.assert_not_called()
    download_service.update_story.assert_not_called()
    rss_repo.mark_processed.assert_not_called()


def test_old_rss_entry_is_checked_even_when_story_metadata_is_newer():
    service, story_service, download_service, rss_repo = make_service()
    entry = make_entry()

    # Metadata was refreshed after this RSS entry was published.
    story = {
        "id": 10,
        "title": "Test Story",
        "last_updated": datetime(2026, 12, 19, tzinfo=timezone.utc),
    }

    setup_unprocessed_entry(rss_repo)
    story_service.get_story_by_site_id.return_value = story
    download_service.update_story.return_value = {"new_chapters": 1}

    service.process_entries([entry])

    download_service.update_story.assert_called_once_with(story)
    rss_repo.mark_processed.assert_called_once_with(1)
