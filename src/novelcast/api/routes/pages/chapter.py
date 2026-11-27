# novelcast/api/router/pages/chapter.py

import logging

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.templating import Jinja2Templates
from starlette.requests import ClientDisconnect

from novelcast.api.deps import (
    get_chapters,
    get_current_user,
    get_progress,
    get_settings,
    get_stats,
    get_stories,
    get_templates,
)
from novelcast.api.routes.pages.helpers import strip_duplicate_title_heading
from novelcast.core.template_context import TemplateContext as ContextKey
from novelcast.core.template_names import TemplateNames
from novelcast.services import ChaptersService, ProgressService, SettingsService, StatsService, StoryService
from novelcast.utils.chapter_order import (
    get_adjacent_chapter_ids,
    unique_chapters,
)

from .preferences import device_preference_key

router = APIRouter()

logger = logging.getLogger(__name__)

PRECACHE_LOOKAHEAD = 3
MAX_HEARTBEAT_SECONDS = 60


@router.get("/chapter")
def chapter(
    request: Request,
    story_id: int | None = None,
    chapter_id: int | None = None,
    stories: StoryService = Depends(get_stories),
    chapters: ChaptersService = Depends(get_chapters),
    progress: ProgressService = Depends(get_progress),
    settings_service: SettingsService = Depends(get_settings),
    current_user: dict | None = Depends(get_current_user),
    templates: Jinja2Templates = Depends(get_templates),
):
    if not story_id or not chapter_id:
        raise HTTPException(status_code=404, detail="Chapter not found")

    story = stories.get_story(story_id)
    if not story:
        raise HTTPException(status_code=404, detail="Story not found")

    chapter = chapters.get_chapter(chapter_id)
    if not chapter or chapter.get("story_id") != story_id:
        raise HTTPException(status_code=404, detail="Chapter not found")

    content = chapters.read_chapter(chapter_id)
    if content is None:
        raise HTTPException(status_code=404, detail="Chapter file missing")

    chapter_sort = "asc"
    device_id = request.cookies.get("novelcast_device_id")
    if current_user and device_id:
        chapter_key = device_preference_key(device_id, "story.chapters.sort")
        if chapter_key:
            chapter_sort = settings_service.get_user_preference(
                current_user["id"], chapter_key, "asc"
            )
    if chapter_sort not in ("asc", "desc"):
        chapter_sort = "asc"

    chapter_list = chapters.list_by_story_filtered(story_id)
    if not chapter_list:
        chapter_list = chapters.list_by_story(story_id)

    prev_id, next_id, upcoming_chapter_ids = get_adjacent_chapter_ids(
        chapter_list,
        chapter_id,
        chapter_sort,
    )
    ids = [int(item["id"]) for item in unique_chapters(chapter_list)]

    read_chapters: set[int] = set()
    if current_user and current_user.get("id"):
        prog = progress.get_progress(current_user["id"], story_id)
        if prog and prog.get("last_chapter_id"):
            last = prog["last_chapter_id"]
            read_chapters = {cid for cid in ids if cid <= last}

    first_unread = next((cid for cid in ids if cid not in read_chapters), None)
    hide_author_notes = story.get("hide_author_notes", True)

    reading_settings_schema = settings_service.get_reading_settings_schema()

    chapter_title = chapter.get("title") or f"Chapter {chapter.get('chapter_number')}"
    content = strip_duplicate_title_heading(content, chapter_title)

    return templates.TemplateResponse(
        TemplateNames.CHAPTER,
        {
            ContextKey.REQUEST: request,
            ContextKey.TITLE: story.get("title"),
            ContextKey.STORY_LINK: story.get("source_url"),
            ContextKey.AUTHOR: story.get("author"),
            ContextKey.CHAPTER: chapter_title,
            ContextKey.CONTENT: content,
            ContextKey.STORY_ID: story_id,
            ContextKey.CHAPTER_ID: chapter_id,
            ContextKey.PREV_CHAPTER_ID: prev_id,
            ContextKey.NEXT_CHAPTER_ID: next_id,
            ContextKey.UPCOMING_CHAPTER_IDS: upcoming_chapter_ids,
            ContextKey.FIRST_UNREAD_CHAPTER_ID: first_unread,
            ContextKey.HIDE_AUTHOR_NOTES: hide_author_notes,
            ContextKey.READING_SETTINGS_SCHEMA: reading_settings_schema,
        },
    )


@router.get("/api/chapter-settings")
async def get_chapter_settings(
    current_user: dict | None = Depends(get_current_user),
    settings_service: SettingsService = Depends(get_settings),
    x_device_id: str | None = Header(default=None, alias="X-Device-Id"),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required")

    try:
        chapter_settings = settings_service.get_chapter_reading_settings(current_user["id"], device_id=x_device_id)
        return {"settings": chapter_settings}
    except Exception as e:
        logger.error(f"Error fetching chapter settings for user {current_user['id']}: {e}")
        return {
            "settings": {
                "theme": "system",
                "fontFamily": "serif",
                "fontSize": 100,
                "lineSpacing": 100,
                "fontWeight": 1,
                "paragraphSpacing": 100,
                "contentPadding": 3,
            }
        }


@router.post("/api/chapter-settings")
async def update_chapter_settings(
    request: Request,
    current_user: dict | None = Depends(get_current_user),
    settings_service: SettingsService = Depends(get_settings),
    x_device_id: str | None = Header(default=None, alias="X-Device-Id"),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required")

    try:
        body = await request.json()
        data = body.get("settings", {})

        settings_service.save_user_settings(
            user_id=current_user["id"],
            device_id=x_device_id,
            chapter_theme=data.get("theme"),
            chapter_font_family=data.get("fontFamily"),
            chapter_font_size=data.get("fontSize"),
            chapter_line_spacing=data.get("lineSpacing"),
            chapter_font_weight=data.get("fontWeight"),
            chapter_paragraph_spacing=data.get("paragraphSpacing"),
            chapter_content_padding=data.get("contentPadding"),
        )

        return {
            "settings": data,
            "message": "Chapter settings saved successfully",
        }

    except ValueError as e:
        logger.warning(f"Validation error for user {current_user['id']}: {e}")
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.error(f"Error saving chapter settings for user {current_user['id']}: {e}")
        raise HTTPException(status_code=500, detail="Failed to save settings") from e


@router.post("/api/chapter-progress")
async def save_chapter_progress(
    request: Request,
    current_user: dict | None = Depends(get_current_user),
    progress: ProgressService = Depends(get_progress),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required")

    try:
        body = await request.json()
    except ClientDisconnect:
        return {"ok": True}

    chapter_id = body.get("chapter_id")
    story_id = body.get("story_id")
    page = body.get("page", 0)
    total_pages = body.get("total_pages", 1)
    anchor = body.get("anchor", 0)

    if not chapter_id or not story_id:
        raise HTTPException(status_code=400, detail="chapter_id and story_id required")

    progress.set_chapter_page(current_user["id"], chapter_id, page, anchor)

    # "Continue reading" pointer — always follows wherever the person
    # most recently read, even if that's an earlier chapter than one
    # they've read before. No forward-only guard here on purpose.
    progress.set_progress(current_user["id"], story_id, chapter_id, page)

    # Opening/reaching a chapter marks all preceding chapters as read.
    # Re-opening an earlier chapter cannot move the furthest pointer backward.
    progress.advance_furthest_chapter(current_user["id"], story_id, chapter_id, page)

    if page >= total_pages - 1:
        # Furthest-chapter tracking for read/unread marking — this one
        # stays forward-only (enforced inside the repository's upsert),
        # so re-reading an earlier chapter never regresses it.
        progress.set_chapter_read(current_user["id"], story_id, chapter_id, True)

    return {"ok": True}


@router.get("/api/chapter-progress")
async def get_chapter_progress(
    chapter_id: int,
    current_user: dict | None = Depends(get_current_user),
    progress: ProgressService = Depends(get_progress),
):
    if not current_user:
        return {"page": 0, "anchor": None}

    result = progress.get_chapter_page(current_user["id"], chapter_id)
    if isinstance(result, dict):
        return {"page": result.get("page", 0), "anchor": result.get("anchor")}
    return {"page": result or 0, "anchor": None}


@router.post("/api/reading-heartbeat")
async def record_reading_heartbeat(
    request: Request,
    current_user: dict | None = Depends(get_current_user),
    stats: StatsService = Depends(get_stats),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required")

    try:
        body = await request.json()
    except ClientDisconnect:
        return {"ok": True}

    seconds = body.get("seconds", 0)
    try:
        seconds = int(seconds)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="seconds must be an integer") from None

    # Clamp rather than reject out-of-range values — a stray large value
    # (e.g. a laptop waking from sleep mid-interval) shouldn't error out
    # the beacon, it should just not count more than the cap.
    seconds = max(0, min(seconds, MAX_HEARTBEAT_SECONDS))
    if seconds == 0:
        return {"ok": True}

    stats.record_heartbeat(current_user["id"], seconds)
    return {"ok": True}
