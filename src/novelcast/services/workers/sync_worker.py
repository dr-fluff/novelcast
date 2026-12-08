import asyncio
import logging
import uuid

logger = logging.getLogger(__name__)


async def _sleep_with_heartbeat(ctx, seconds: float) -> None:
    """Keep the health signal current while the worker waits for its schedule."""
    remaining = max(0.0, seconds)
    while remaining > 0:
        ctx.health_check.mark_worker_ping()
        interval = min(60.0, remaining)
        await asyncio.sleep(interval)
        remaining -= interval


async def auto_sync_worker(ctx):
    logger.info("Auto-sync worker started")

    try:
        ctx.health_check.mark_worker_ping()
        if ctx.library_sync.update_on_startup_enabled():
            await _run_auto_check(ctx)

        while True:
            ctx.health_check.mark_worker_ping()
            if not ctx.library_sync.auto_sync_enabled():
                await _sleep_with_heartbeat(ctx, 60)
                continue

            delay = ctx.library_sync.next_check_delay_seconds()
            await _sleep_with_heartbeat(ctx, delay)

            await _run_auto_check(ctx)

    except asyncio.CancelledError:
        logger.info("Auto-sync worker stopped")
        raise

    except Exception:
        logger.exception("Auto-sync worker crashed")


async def _run_auto_check(ctx):
    if not ctx.library_sync.auto_sync_enabled():
        return

    job_id = f"auto-sync-{uuid.uuid4().hex[:6]}"

    try:
        sync_svc = ctx.library_sync
        stories_svc = ctx.stories
        logger.info("Auto-sync check starting", extra={"job_id": job_id})

        auto_stories = [s["id"] for s in stories_svc.get_all_stories() if s.get("auto_update")]

        if not auto_stories:
            await asyncio.to_thread(sync_svc.check_updates)
            return

        result = await asyncio.to_thread(sync_svc.check_updates, auto_stories)

        requires_full_update = any(
            story.get("requires_full_update")
            for story in result.get("stories", [])
        )
        if result.get("pending_chapters", 0) > 0 or requires_full_update:
            await asyncio.to_thread(sync_svc.update_all, auto_stories)
        else:
            # A Royal Road cover can change without a chapter update.
            await asyncio.to_thread(sync_svc.refresh_covers, auto_stories)

    except Exception:
        logger.exception("Auto-sync check failed", extra={"job_id": job_id})
