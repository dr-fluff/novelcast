#novelcast/api/routes/pages/admin_pages.py
import json
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError

from novelcast.api.deps import (
    get_chapter_filter,
    get_current_user,
    get_health_check,
    get_library_sync,
    get_settings,
    get_stories,
    get_templates,
    get_users,
)
from novelcast.core import setting_keys
from novelcast.core.logging import log_buffer
from novelcast.core.template_context import TemplateContext as ContextKey
from novelcast.core.template_names import TemplateNames
from novelcast.services import (
    ChapterFilterService,
    HealthCheckService,
    LibrarySyncService,
    SettingsService,
    StoryService,
    UserService,
)
from novelcast.utils.password_validation import validate_password_strength

from starlette.background import BackgroundTask
from starlette.responses import JSONResponse

from novelcast.api.deps import get_database_relocation
from novelcast.services.database_relocation_service import (
    DatabaseRelocationError,
    DatabaseRelocationService,
)
class DatabaseRelocationRequest(BaseModel):
    new_path: str


router = APIRouter()


def _recent_runtime_errors(limit: int = 3) -> list[dict]:
    """Return a compact, safe error summary for the administrator dashboard."""
    lines, _ = log_buffer.drain()
    errors = []
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except (TypeError, json.JSONDecodeError):
            continue
        if entry.get("level") not in {"ERROR", "CRITICAL"}:
            continue
        errors.append(
            {
                "timestamp": entry.get("timestamp", ""),
                "message": entry.get("message", "Unknown error"),
            }
        )
        if len(errors) == limit:
            break
    return errors


@router.get("/admin")
def admin_dashboard(
    request: Request,
    settings: SettingsService = Depends(get_settings),
    stories: StoryService = Depends(get_stories),
    library_sync: LibrarySyncService = Depends(get_library_sync),
    users: UserService = Depends(get_users),
    current_user: dict | None = Depends(get_current_user),
    templates: Jinja2Templates = Depends(get_templates),
    health_svc: HealthCheckService = Depends(get_health_check),
):
    if not current_user or not current_user.get("is_root"):
        raise HTTPException(status_code=403, detail="Admin access required")

    all_users = users.get_all_users()
    all_stories = stories.get_all_stories()
    pending = library_sync.pending_count()

    stats = {
        "total_users": len(all_users),
        "total_stories": len(all_stories),
        "pending_syncs": pending,
        "pending_chapters": library_sync.pending_chapter_count(),
        "need_attention": 0,
    }

    health_checks = [r.as_dict() for r in health_svc.run_all(pending_syncs=pending)]
    failing_checks = sum(check["status"] == "not_healthy" for check in health_checks)
    warning_checks = sum(check["status"] in {"warning", "not_configured"} for check in health_checks)
    recent_errors = _recent_runtime_errors()
    stats["need_attention"] = failing_checks + warning_checks + len(recent_errors)
    health_summary = {
        "status": "not_healthy" if failing_checks else "warning" if warning_checks or recent_errors else "healthy",
        "detail": (
            f"{failing_checks} critical issue{'s' if failing_checks != 1 else ''} need attention"
            if failing_checks
            else f"{warning_checks} item{'s' if warning_checks != 1 else ''} need review"
            if warning_checks
            else f"{len(recent_errors)} recent error{'s' if len(recent_errors) != 1 else ''} recorded"
            if recent_errors
            else "All monitored services are operating normally"
        ),
    }

    return templates.TemplateResponse(
        TemplateNames.ADMIN,
        {
            ContextKey.REQUEST: request,
            ContextKey.USER: current_user,
            ContextKey.STATS: stats,
            ContextKey.HEALTH_CHECKS: health_checks,
            ContextKey.USERS: all_users,
            "health_summary": health_summary,
            "recent_errors": recent_errors,
            "last_sync": library_sync.last_update_check(),
        },
    )


@router.post("/admin/check-updates")
def check_updates(
    current_user: dict | None = Depends(get_current_user),
    library_sync: LibrarySyncService = Depends(get_library_sync),
):
    if not current_user or not current_user.get("is_root"):
        raise HTTPException(status_code=403, detail="Admin access required")

    result = library_sync.check_updates()
    pending_stories = result.get("stories_with_updates", 0)
    pending_chapters = result.get("pending_chapters", 0)

    return {
        **result,
        "message": f"{pending_stories} stories have {pending_chapters} new chapters available.",
    }


@router.get("/admin/users")
def users(
    request: Request,
    users: UserService = Depends(get_users),
    current_user: dict | None = Depends(get_current_user),
    templates: Jinja2Templates = Depends(get_templates),
):
    if not current_user or not current_user.get("is_root"):
        raise HTTPException(status_code=403, detail="Admin access required")

    return templates.TemplateResponse(
        TemplateNames.USERS,
        {
            ContextKey.REQUEST: request,
            ContextKey.USER: current_user,
            ContextKey.USERS: users.get_all_users(),
        },
    )


@router.post("/admin/users/{user_id}/delete")
def delete_user(
    user_id: int,
    users: UserService = Depends(get_users),
    current_user: dict | None = Depends(get_current_user),
):
    if not current_user or not current_user.get("is_root"):
        raise HTTPException(status_code=403, detail="Admin access required")
    if current_user.get("id") == user_id:
        raise HTTPException(status_code=400, detail="You cannot delete your own account")

    target_user = users.get_user_by_id(user_id)
    if not target_user:
        raise HTTPException(status_code=404, detail="User not found")

    if target_user.get("is_root"):
        admin_count = sum(account.get("is_root", False) for account in users.get_all_users())
        if admin_count <= 1:
            raise HTTPException(status_code=400, detail="You cannot delete the last admin account")

    users.delete_user(user_id)
    return RedirectResponse("/admin/users?success=deleted", status_code=303)


@router.get("/admin/users/{user_id}/edit")
def edit_user_page(
    request: Request,
    user_id: int,
    users: UserService = Depends(get_users),
    current_user: dict | None = Depends(get_current_user),
    templates: Jinja2Templates = Depends(get_templates),
):
    if not current_user or not current_user.get("is_root"):
        raise HTTPException(status_code=403, detail="Admin access required")

    target_user = users.get_user_by_id(user_id)
    if not target_user:
        raise HTTPException(status_code=404, detail="User not found")

    return templates.TemplateResponse(
        TemplateNames.USER_FORM,
        {
            ContextKey.REQUEST: request,
            ContextKey.USER: current_user,
            ContextKey.ERROR: request.query_params.get("error"),
            ContextKey.MODE: "edit",
            ContextKey.FORM_ACTION: f"/admin/users/{user_id}/edit",
            ContextKey.SUBMIT_LABEL: "Save Changes",
            ContextKey.BACK_URL: "/admin/users",
            ContextKey.BACK_LABEL: "← Back to Users",
            ContextKey.SHOW_ROLE: True,
            ContextKey.FORM_USER: target_user,
        },
    )


@router.post("/admin/users/{user_id}/edit")
def edit_user(
    user_id: int,
    username: str = Form(...),
    password: str | None = Form(None),
    password_confirm: str | None = Form(None),
    role: str = Form("user"),
    users: UserService = Depends(get_users),
    current_user: dict | None = Depends(get_current_user),
):
    if not current_user or not current_user.get("is_root"):
        raise HTTPException(status_code=403, detail="Admin access required")
    if current_user.get("id") == user_id and role != "admin":
        return RedirectResponse(f"/admin/users/{user_id}/edit?error=demote", status_code=303)
    if role not in {"user", "admin"} or (password and password != password_confirm):
        return RedirectResponse(f"/admin/users/{user_id}/edit?error=invalid", status_code=303)

    if password and validate_password_strength(password):
        return RedirectResponse(f"/admin/users/{user_id}/edit?error=weak_password", status_code=303)

    try:
        updated = users.update_user(
            user_id,
            username=username,
            password=password,
            is_root=(role == "admin"),
        )
    except ValueError:
        return RedirectResponse(f"/admin/users/{user_id}/edit?error=invalid", status_code=303)
    except IntegrityError:
        return RedirectResponse(f"/admin/users/{user_id}/edit?error=exists", status_code=303)

    if not updated:
        raise HTTPException(status_code=404, detail="User not found")
    return RedirectResponse("/admin/users?success=updated", status_code=303)


class PatternRequest(BaseModel):
    pattern: str
    description: str = ""


class PatternTestRequest(BaseModel):
    pattern: str
    samples: list[str]


class PatternUpdateRequest(BaseModel):
    enabled: bool | None = None


@router.get("/admin/chapter-patterns")
def chapter_patterns_page(
    request: Request,
    chapter_filter: ChapterFilterService = Depends(get_chapter_filter),
    current_user: dict | None = Depends(get_current_user),
    templates: Jinja2Templates = Depends(get_templates),
):
    if not current_user or not current_user.get("is_root"):
        raise HTTPException(status_code=403, detail="Admin access required")

    # Get all patterns from DB (builtin + custom)
    all_patterns = chapter_filter.get_all_patterns()

    return templates.TemplateResponse(
        TemplateNames.CHAPTER_PATTERNS,
        {
            ContextKey.REQUEST: request,
            ContextKey.USER: current_user,
            ContextKey.CHAPTER_PATTERNS: all_patterns,
        },
    )


@router.post("/admin/chapter-patterns")
def create_pattern(
    req: PatternRequest,
    chapter_filter: ChapterFilterService = Depends(get_chapter_filter),
    current_user: dict | None = Depends(get_current_user),
):
    if not current_user or not current_user.get("is_root"):
        raise HTTPException(status_code=403, detail="Admin access required")

    try:
        result = chapter_filter.add_pattern(req.pattern, req.description)
        return result
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/admin/chapter-patterns/test")
def test_pattern(
    req: PatternTestRequest,
    chapter_filter: ChapterFilterService = Depends(get_chapter_filter),
    current_user: dict | None = Depends(get_current_user),
):
    if not current_user or not current_user.get("is_root"):
        raise HTTPException(status_code=403, detail="Admin access required")

    try:
        results = chapter_filter.test_pattern(req.pattern, req.samples)
        return results
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.patch("/admin/chapter-patterns/{pattern_id}")
def update_pattern(
    pattern_id: int,
    req: PatternUpdateRequest,
    chapter_filter: ChapterFilterService = Depends(get_chapter_filter),
    current_user: dict | None = Depends(get_current_user),
):
    if not current_user or not current_user.get("is_root"):
        raise HTTPException(status_code=403, detail="Admin access required")

    if req.enabled is not None:
        chapter_filter.set_enabled(pattern_id, req.enabled)

    return {"success": True}


@router.delete("/admin/chapter-patterns/{pattern_id}")
def delete_pattern(
    pattern_id: int,
    chapter_filter: ChapterFilterService = Depends(get_chapter_filter),
    current_user: dict | None = Depends(get_current_user),
):
    if not current_user or not current_user.get("is_root"):
        raise HTTPException(status_code=403, detail="Admin access required")

    try:
        chapter_filter.delete_pattern(pattern_id)
        return {"success": True}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/admin/logs")
def logs(
    request: Request,
    current_user: dict | None = Depends(get_current_user),
    templates: Jinja2Templates = Depends(get_templates),
):
    if not current_user or not current_user.get("is_root"):
        raise HTTPException(status_code=403, detail="Admin access required")

    return templates.TemplateResponse(
        TemplateNames.LOGS,
        {
            ContextKey.REQUEST: request,
            ContextKey.USER: current_user,
        },
    )


@router.get("/admin/logs/raw")
def raw_logs(
    current_user: dict | None = Depends(get_current_user),
    settings: SettingsService = Depends(get_settings),
):
    if not current_user or not current_user.get("is_root"):
        raise HTTPException(status_code=403, detail="Admin access required")

    configured_path = settings.get(setting_keys.LOGGING_SETTINGS.FILE).value
    log_dir = Path(configured_path).resolve().parent

    files = sorted(
        log_dir.glob("*.log"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )

    if not files:
        raise HTTPException(status_code=404, detail="No log files found")

    response = FileResponse(
        path=files[0],
        media_type="text/plain",
    )
    response.headers["Content-Disposition"] = f'inline; filename="{files[0].name}"'

    return response


@router.post("/admin/database/relocate")
def relocate_database(
    req: DatabaseRelocationRequest,
    relocation: DatabaseRelocationService = Depends(get_database_relocation),
    current_user: dict | None = Depends(get_current_user),
):
    if not current_user or not current_user.get("is_root"):
        raise HTTPException(status_code=403, detail="Admin access required")

    try:
        relocation.relocate(req.new_path)
    except DatabaseRelocationError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    return {"success": True, "message": "Database moved and is now live at the new location."}

