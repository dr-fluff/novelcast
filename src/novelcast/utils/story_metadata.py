import json
from pathlib import Path


def write_story_metadata_export(story: dict, base_dir: str | Path) -> Path:
    metadata = {
        "title": story.get("title"),
        "author": story.get("author"),
        "subtitle": story.get("subtitle"),
        "description": story.get("description"),
        "publish_year": story.get("publish_year"),
        "language": story.get("language"),
        "source_url": story.get("source_url"),
        "story_site_id": story.get("story_site_id"),
        "series": story.get("series_list") or [],
        "genres": story.get("genres_list") or [],
        "tags": story.get("tags_list") or [],
    }
    metadata_path = Path(base_dir) / "metadata.json"
    metadata_path.write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return metadata_path
