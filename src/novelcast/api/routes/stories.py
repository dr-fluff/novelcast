# novelcast/api/routes/stories.py

from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from novelcast.api.deps import get_stories
from novelcast.services import StoryService
from novelcast.services.author_profile_service import (
    fetch_author_profile as scrape_author_profile,
)
from novelcast.services.author_profile_service import (
    merge_author_profile,
)
from novelcast.services.scrapers.exceptions import ScraperUnavailableError

from .utils import require_admin

router = APIRouter(tags=["stories"])

def _profile_source_url(author: dict, requested_url: str | None) -> str | None:
    if requested_url:
        return requested_url

    profile_link = next(
        (
            link.get("url")
            for link in author.get("links", [])
            if link.get("label") == "Royal Road profile"
            and "/profile/" in urlparse(link.get("url", "")).path
        ),
        None,
    )
    story_urls = [story.get("source_url") for story in author.get("stories", [])]
    return profile_link or next((url for url in story_urls if url), None)


# ── schemas ────────────────────────────────────────────────────────────────


class StoryMetadataUpdate(BaseModel):
    title: str
    author: str | None = None
    author_id: int | None = None
    subtitle: str | None = None
    description: str | None = None
    publish_year: int | None = None
    language: str | None = None
    series: list[str] | None = None
    genres: list[str] | None = None
    tags: list[str] | None = None
    source_url: str | None = None
    auto_update: bool | None = None
    telegram_notifications: bool | None = None
    hide_author_notes: bool | None = None
    chapter_regex: str | None = None


class AuthorUpdate(BaseModel):
    name: str
    bio: str | None = None
    picture_path: str | None = None
    links: list[dict] | None = None
    force: bool = False


class AuthorLinkItem(BaseModel):
    label: str
    url: str


class AuthorLinksUpdate(BaseModel):
    links: list[AuthorLinkItem]


class AuthorPictureFetch(BaseModel):
    source_url: str | None = None


class AuthorMerge(BaseModel):
    duplicate_ids: list[int]


@router.patch("/{story_id}/metadata")
def update_story_metadata(
    request: Request,
    story_id: int,
    body: StoryMetadataUpdate,
    stories: StoryService = Depends(get_stories),
):
    if not stories.get_story(story_id):
        raise HTTPException(status_code=404, detail="Story not found")
    if body.author and body.author_id:
        conflict = stories.find_author_collision(body.author, exclude_id=body.author_id)
        if conflict:
            raise HTTPException(
                status_code=409,
                detail={"conflict": conflict, "duplicate_id": body.author_id},
            )
    # Only a request that includes chapter_regex changes it; an empty value clears the filter.
    extra = {"chapter_regex": body.chapter_regex} if "chapter_regex" in body.model_fields_set else {}
    try:
        updated = stories.update_story_metadata(
            story_id=story_id,
            title=body.title,
            author=body.author,
            subtitle=body.subtitle,
            description=body.description,
            publish_year=body.publish_year,
            language=body.language,
            series=body.series,
            genres=body.genres,
            tags=body.tags,
            source_url=body.source_url,
            auto_update=body.auto_update,
            telegram_notifications=body.telegram_notifications,
            hide_author_notes=body.hide_author_notes,
            **extra,
        )
        request.app.state.ctx.emit("story_updated", {"story_id": story_id})
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e
    return {"status": "ok", "story": updated}


# ── story endpoints ────────────────────────────────────────────────────────


@router.get("/{story_id}")
def get_story(
    story_id: int,
    stories: StoryService = Depends(get_stories),
):
    story = stories.get_story(story_id)
    if not story:
        raise HTTPException(status_code=404, detail="Story not found")
    return {"story": story}


@router.delete("/{story_id}")
def delete_story(
    story_id: int,
    stories: StoryService = Depends(get_stories),
    current_user: dict = Depends(require_admin),
):
    if not current_user or not current_user.get("is_root"):
        raise HTTPException(status_code=403, detail="Admins only")
    if not stories.get_story(story_id):
        raise HTTPException(status_code=404, detail="Story not found")
    try:
        stories.delete_story(story_id)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e
    return {"status": "ok"}


# ── author endpoints ───────────────────────────────────────────────────────


@router.get("/authors/{author_id}")
def get_author_detail(
    author_id: int,
    stories: StoryService = Depends(get_stories),
):
    author = stories.get_author(author_id)
    if not author:
        raise HTTPException(status_code=404, detail="Author not found")
    return {"author": author}


@router.post("/authors/{author_id}/profile/fetch")
async def fetch_author_profile(
    author_id: int,
    body: AuthorPictureFetch,
    stories: StoryService = Depends(get_stories),
):
    author = stories.get_author(author_id)
    if not author:
        raise HTTPException(status_code=404, detail="Author not found")

    source_url = _profile_source_url(author, body.source_url)
    if not source_url:
        raise HTTPException(status_code=400, detail="No source story is available for this author")

    try:
        profile = await scrape_author_profile(source_url, author.get("name"))
    except (httpx.HTTPError, ScraperUnavailableError) as e:
        raise HTTPException(status_code=502, detail=f"Could not fetch author profile: {e}") from e

    if not any((profile["name"], profile["bio"], profile["picture_url"], profile["links"])):
        raise HTTPException(status_code=404, detail="No author profile information was found at the source")

    return {"status": "ok", "profile": profile}


@router.post("/authors/{author_id}/profile/import")
async def import_author_profile(
    author_id: int,
    body: AuthorPictureFetch,
    stories: StoryService = Depends(get_stories),
):
    author = stories.get_author(author_id)
    if not author:
        raise HTTPException(status_code=404, detail="Author not found")

    source_url = _profile_source_url(author, body.source_url)
    if not source_url:
        raise HTTPException(status_code=400, detail="No source story is available for this author")

    try:
        profile = await scrape_author_profile(source_url, author.get("name"))
    except (httpx.HTTPError, ScraperUnavailableError) as e:
        raise HTTPException(status_code=502, detail=f"Could not fetch author profile: {e}") from e

    if not any((profile["name"], profile["bio"], profile["picture_url"], profile["links"])):
        raise HTTPException(status_code=404, detail="No author profile information was found at the source")

    update = merge_author_profile(author, profile)
    updated = stories.update_author(
        author_id,
        name=update["name"],
        bio=update["bio"],
        picture_path=update["picture_path"],
        links=update["links"],
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Author not found")
    if "conflict" in updated:
        raise HTTPException(status_code=409, detail={"conflict": updated["conflict"]})
    return {"status": "ok", "author": updated, "imported": profile}


@router.patch("/authors/{author_id}")
def update_author_detail(
    author_id: int,
    body: AuthorUpdate,
    stories: StoryService = Depends(get_stories),
):
    try:
        updated = stories.update_author(
            author_id,
            name=body.name,
            bio=body.bio,
            picture_path=body.picture_path,
            links=body.links,
            force=body.force,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e
    if not updated:
        raise HTTPException(status_code=404, detail="Author not found")
    if "conflict" in updated:
        raise HTTPException(status_code=409, detail={"conflict": updated["conflict"]})
    return {"status": "ok", "author": updated}


@router.delete("/authors/{author_id}")
def delete_author(
    author_id: int,
    stories: StoryService = Depends(get_stories),
    current_user: dict = Depends(require_admin),
):
    if not current_user or not current_user.get("is_root"):
        raise HTTPException(status_code=403, detail="Admins only")
    if not stories.get_author(author_id):
        raise HTTPException(status_code=404, detail="Author not found")
    try:
        if not stories.delete_author(author_id):
            raise HTTPException(status_code=404, detail="Author not found")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e
    return {"status": "ok"}


@router.post("/authors/{author_id}/merge")
def merge_authors(
    author_id: int,
    body: AuthorMerge,
    stories: StoryService = Depends(get_stories),
):
    if not stories.get_author(author_id):
        raise HTTPException(status_code=404, detail="Author not found")
    try:
        merged = stories.merge_authors(author_id, body.duplicate_ids)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e
    return {"status": "ok", "author": merged}


@router.get("/{story_id}/authors")
def get_story_authors(
    story_id: int,
    stories: StoryService = Depends(get_stories),
):
    if not stories.get_story(story_id):
        raise HTTPException(status_code=404, detail="Story not found")
    return {"authors": stories.get_story_authors(story_id)}


@router.patch("/{story_id}/authors/{author_id}")
def update_story_author(
    story_id: int,
    author_id: int,
    body: AuthorUpdate,
    stories: StoryService = Depends(get_stories),
):
    if not stories.get_story(story_id):
        raise HTTPException(status_code=404, detail="Story not found")
    try:
        updated = stories.update_author(
            author_id,
            name=body.name,
            bio=body.bio,
            picture_path=body.picture_path,
            links=body.links,
            force=body.force,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e
    if not updated:
        raise HTTPException(status_code=404, detail="Author not found")
    if "conflict" in updated:
        raise HTTPException(status_code=409, detail={"conflict": updated["conflict"]})
    return {"status": "ok", "author": updated}


@router.put("/{story_id}/authors/{author_id}/links")
def set_author_links(
    story_id: int,
    author_id: int,
    body: AuthorLinksUpdate,
    stories: StoryService = Depends(get_stories),
):
    if not stories.get_story(story_id):
        raise HTTPException(status_code=404, detail="Story not found")
    try:
        saved = stories.set_author_links(
            author_id,
            [{"label": lnk.label, "url": lnk.url} for lnk in body.links],
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e
    return {"status": "ok", "links": saved}