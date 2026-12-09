"""Reusable user-facing errors for story download and update operations."""

_PRESERVED_CHAPTERS_SUFFIX = "Existing chapters were preserved; try again later."


def downloaded_epub_missing_latest_chapter(downloaded: int, expected: int) -> str:
    return (
        "The downloaded EPUB does not contain the source's latest chapter "
        f"(chapter {downloaded}; source has chapter {expected}). "
        f"{_PRESERVED_CHAPTERS_SUFFIX}"
    )


def shorter_epub_could_not_be_aligned() -> str:
    return (
        "The fresh EPUB has fewer parsed chapters than the library, "
        "and its chapter titles could not be safely aligned. "
        f"{_PRESERVED_CHAPTERS_SUFFIX}"
    )


def source_metadata_missing(story_id: int) -> str:
    return f"The source returned no metadata for story {story_id}."
