# novelcast/tests/test_story_chapter_regex.py
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from novelcast.db.base import Base
from novelcast.db.models.settings import StorySetting
from novelcast.db.models.story import Story
from novelcast.db.repositories.stories_repository import StoriesRepository, _to_dict
from novelcast.services.story_service import StoryService

PATREON_URL = "https://www.patreon.com/c/mashtonxx/posts#cast=abc123"


def _make_story(source_url, settings=None):
    story = Story(title="Example", author="Author", source_url=source_url)
    story.settings = settings or []
    story.genres = []
    story.tags = []
    story.series = []
    return story


def test_story_dict_reports_patreon_sources_and_their_filter():
    story = _make_story(PATREON_URL, [StorySetting(name="patreon.chapter_regex", value="^Chapter \\d+")])

    result = _to_dict(story)

    assert result["is_patreon"] is True
    assert result["chapter_regex"] == "^Chapter \\d+"


def test_story_dict_for_other_sources_has_no_filter():
    result = _to_dict(_make_story("https://www.royalroad.com/fiction/1"))

    assert result["is_patreon"] is False
    assert result["chapter_regex"] is None


def test_lookalike_hosts_are_not_patreon():
    assert _to_dict(_make_story("https://notpatreon.com/x"))["is_patreon"] is False


@pytest.fixture
def service_and_ids():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    repo = StoriesRepository(sessionmaker(bind=engine))
    service = StoryService(repo)
    patreon_id = repo.create("Patreon story", "Creator", PATREON_URL)
    royal_road_id = repo.create("RR story", "Writer", "https://www.royalroad.com/fiction/1")
    return service, repo, patreon_id, royal_road_id


def _save(service, story_id, **extra):
    return service.update_story_metadata(story_id=story_id, title="Title", author="Creator", **extra)


def test_chapter_regex_is_saved_and_reported_back(service_and_ids):
    service, repo, patreon_id, _ = service_and_ids

    updated = _save(service, patreon_id, chapter_regex="  ^MBOT Chapter \\d+  ")

    assert repo.get_story_setting(patreon_id, "patreon.chapter_regex") == "^MBOT Chapter \\d+"
    assert updated["chapter_regex"] == "^MBOT Chapter \\d+"


def test_empty_chapter_regex_clears_the_filter(service_and_ids):
    service, repo, patreon_id, _ = service_and_ids
    _save(service, patreon_id, chapter_regex="^Chapter")

    updated = _save(service, patreon_id, chapter_regex="")

    assert repo.get_story_setting(patreon_id, "patreon.chapter_regex") is None
    assert updated["chapter_regex"] is None


def test_leaving_chapter_regex_out_keeps_the_existing_filter(service_and_ids):
    service, repo, patreon_id, _ = service_and_ids
    _save(service, patreon_id, chapter_regex="^Chapter")

    _save(service, patreon_id)

    assert repo.get_story_setting(patreon_id, "patreon.chapter_regex") == "^Chapter"


def test_invalid_regex_is_rejected_without_saving_anything(service_and_ids):
    service, repo, patreon_id, _ = service_and_ids

    with pytest.raises(ValueError, match="Invalid chapter title filter"):
        service.update_story_metadata(story_id=patreon_id, title="Changed", author="Creator", chapter_regex="([")

    assert repo.get_by_id(patreon_id)["title"] == "Patreon story"
    assert repo.get_story_setting(patreon_id, "patreon.chapter_regex") is None


def test_chapter_regex_is_refused_for_non_patreon_stories(service_and_ids):
    service, repo, _, royal_road_id = service_and_ids

    with pytest.raises(ValueError, match="only applies to Patreon"):
        _save(service, royal_road_id, chapter_regex="^Chapter")

    assert repo.get_story_setting(royal_road_id, "patreon.chapter_regex") is None


@pytest.fixture
def client_and_repo():
    from unittest.mock import MagicMock

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy.pool import StaticPool

    from novelcast.api.deps import get_stories
    from novelcast.api.routes import stories as stories_routes

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    repo = StoriesRepository(sessionmaker(bind=engine))
    service = StoryService(repo)
    story_id = repo.create("Patreon story", "Creator", PATREON_URL)

    app = FastAPI()
    app.include_router(stories_routes.router, prefix="/api/stories")
    app.dependency_overrides[get_stories] = lambda: service
    app.state.ctx = MagicMock()
    return TestClient(app), repo, story_id


def test_route_only_changes_the_filter_when_it_is_sent(client_and_repo):
    client, repo, story_id = client_and_repo
    url = f"/api/stories/{story_id}/metadata"

    saved = client.patch(url, json={"title": "T", "author": "Creator", "chapter_regex": "^Chapter"})
    untouched = client.patch(url, json={"title": "T2", "author": "Creator"})
    kept = repo.get_story_setting(story_id, "patreon.chapter_regex")
    cleared = client.patch(url, json={"title": "T3", "author": "Creator", "chapter_regex": ""})

    assert saved.status_code == untouched.status_code == cleared.status_code == 200
    assert kept == "^Chapter"
    assert repo.get_story_setting(story_id, "patreon.chapter_regex") is None


def test_route_returns_400_for_an_invalid_filter(client_and_repo):
    client, repo, story_id = client_and_repo

    response = client.patch(
        f"/api/stories/{story_id}/metadata", json={"title": "T", "author": "Creator", "chapter_regex": "(["}
    )

    assert response.status_code == 400
    assert "Invalid chapter title filter" in response.json()["detail"]