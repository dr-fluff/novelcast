import logging

from novelcast.parser.story_parser import StoryParser


class StubParser:
    def parse(self, raw):
        return raw


class StubRegistry:
    def get(self, _name):
        return StubParser()


def test_story_parser_debug_log_summarizes_chapters(caplog):
    parser = StoryParser(StubRegistry())
    raw = {
        "title": "Example Story",
        "file_path": "/tmp/story.epub",
        "chapters": [{"title": f"Chapter {number}"} for number in range(500)],
    }

    with caplog.at_level(logging.DEBUG, logger="novelcast.parser.story_parser"):
        parser.parse(raw)

    assert "chapter_count=500" in caplog.text
    assert "Chapter 1" not in caplog.text
    assert "story.epub" not in caplog.text
    assert "Using parser: StubParser" in caplog.text
    assert "object at 0x" not in caplog.text
