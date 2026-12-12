# novelcast/engine/engine_orchestrator.py

import inspect
import logging

logger = logging.getLogger(__name__)


class StoryDownloadOrchestrator:
    def __init__(self, selector):
        self.selector = selector

    def download(
        self,
        url: str,
        progress_callback=None,
        story_match: str | None = None,
        existing_epub: str | None = None,
    ) -> dict:
        engine = self.selector.get_engine(url)
        logger.debug("Using engine: %s", engine.__class__.__name__)

        if existing_epub and hasattr(engine, "update_epub"):
            return engine.update_epub(url, existing_epub, progress_callback=progress_callback)

        kwargs = {"progress_callback": progress_callback}
        if story_match and "story_match" in inspect.signature(engine.fetch).parameters:
            kwargs["story_match"] = story_match

        return engine.fetch(url, **kwargs)

    def supports_chapter_ranges(self, url: str) -> bool:
        engine = self.selector.get_engine(url)
        return callable(getattr(engine, "fetch_chapter_range", None))

    def download_chapter_range(
        self,
        url: str,
        start: int,
        end: int,
        progress_callback=None,
    ) -> dict:
        engine = self.selector.get_engine(url)
        fetch_range = getattr(engine, "fetch_chapter_range", None)
        if not callable(fetch_range):
            raise NotImplementedError(f"{engine.__class__.__name__} does not support chapter-range downloads")
        return fetch_range(url, start, end, progress_callback=progress_callback)

    def check_updates(self, url: str, story_match: str | None = None) -> dict:
        engine = self.selector.get_engine(url)
        logger.debug("Checking updates with engine: %s", engine.__class__.__name__)

        kwargs = {}
        if story_match and "story_match" in inspect.signature(engine.check_updates).parameters:
            kwargs["story_match"] = story_match

        return engine.check_updates(url, **kwargs)
