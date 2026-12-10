# novelcast/parser/story_parser.py


import logging

from novelcast.parser.registry import ParserRegistry

logger = logging.getLogger(__name__)


class StoryParser:
    def __init__(self, registry: ParserRegistry):
        self.registry = registry
        logger.debug("StoryParser initialized with registry type: %s", type(registry).__name__)

    def parse(self, raw: dict) -> dict:
        raw_chapters = raw.get("chapters") or raw.get("zchapters")
        chapter_count = len(raw_chapters) if isinstance(raw_chapters, (list, tuple)) else None
        logger.debug(
            "Parsing story data: title=%r format=%s chapter_count=%s has_file=%s",
            raw.get("title"),
            raw.get("format", "fanficfare"),
            chapter_count,
            bool(raw.get("file_path")),
        )
        if raw.get("file_path"):
            parser = self.registry.get("epub")
        else:
            format_name = raw.get("format", "fanficfare")
            parser = self.registry.get(format_name)

        logger.debug("Using parser: %s", type(parser).__name__)
        return parser.parse(raw)
