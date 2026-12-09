import re

_CHAPTER_NUMBER_RE = re.compile(r"(?i)\bchapter\s*#?\s*(\d+(?:\.\d+)*)\b")
# Before captured labels were stored, book/volume titles fell back to the
# unique spine index because their author-facing labels can restart.
_BOOK_CHAPTER_RE = re.compile(
    r"(?i)\b(?:book|volume|vol\.)\b.*?\bchapter\s*#?\s*\d+\b"
)
_BRACKETED_LABEL_RE = re.compile(r"\[[^\]]*\]")
_PART_NUMBER_RE = re.compile(r"(?i)\bpart\s*(\d+)\b")


def _ordering_title(chapter: dict) -> str:
    title = str(chapter.get("title") or "")
    return _BRACKETED_LABEL_RE.sub("", title)


def chapter_order_number(chapter: dict) -> int | float:
    sequence_number = chapter.get("chapter_number")
    if sequence_number is not None:
        return int(sequence_number)

    label_number = chapter.get("label_number")
    if label_number is not None and re.fullmatch(r"\d+(?:\.\d+)*", str(label_number).strip()):
        value = str(label_number).strip()
        return float(value) if "." in value else int(value)

    title = _ordering_title(chapter)
    if _BOOK_CHAPTER_RE.search(str(title)):
        return int(chapter.get("chapter_number") or 0)
    match = _CHAPTER_NUMBER_RE.search(str(title))
    if match:
        value = match.group(1)
        return float(value) if "." in value else int(value)
    return int(chapter.get("chapter_number") or 0)


def normalized_title(chapter: dict) -> str:
    return " ".join(str(chapter.get("title") or "").lower().split())


def _chapter_sort_key(chapter: dict) -> tuple:
    title = _ordering_title(chapter)
    part_match = _PART_NUMBER_RE.search(str(title))
    part_number = int(part_match.group(1)) if part_match else 0
    return (
        int(chapter.get("chapter_number") or 0),
        part_number,
        int(chapter.get("id") or 0),
    )


def unique_chapters(chapters: list[dict]) -> list[dict]:
    canonical_by_title: dict[str, dict] = {}

    for chapter in chapters:
        title = normalized_title(chapter)
        if not title:
            continue

        current = canonical_by_title.get(title)
        if current is None:
            canonical_by_title[title] = chapter
            continue

        title_number = _chapter_label_number(chapter)
        current_title_number = _chapter_label_number(current)
        current_stored = int(current.get("chapter_number") or 0)
        stored = int(chapter.get("chapter_number") or 0)

        current_matches = current_stored == current_title_number
        candidate_matches = stored == title_number
        if candidate_matches and not current_matches:
            canonical_by_title[title] = chapter
        elif candidate_matches == current_matches:
            if int(chapter.get("id") or 0) > int(current.get("id") or 0):
                canonical_by_title[title] = chapter

    untitled = [chapter for chapter in chapters if not normalized_title(chapter)]
    return sorted([*canonical_by_title.values(), *untitled], key=_chapter_sort_key)


def _chapter_label_number(chapter: dict) -> int | float:
    label_number = chapter.get("label_number")
    if label_number is not None and re.fullmatch(r"\d+(?:\.\d+)*", str(label_number).strip()):
        value = str(label_number).strip()
        return float(value) if "." in value else int(value)

    match = _CHAPTER_NUMBER_RE.search(_ordering_title(chapter))
    if match:
        value = match.group(1)
        return float(value) if "." in value else int(value)
    return int(chapter.get("chapter_number") or 0)


def get_adjacent_chapter_ids(
    chapters: list[dict], chapter_id: int, chapter_sort: str = "asc"
) -> tuple[int | None, int | None, list[int]]:
    ordered = unique_chapters(chapters)
    if chapter_sort == "desc":
        ordered.reverse()

    ids = [int(chapter["id"]) for chapter in ordered]
    idx = next((i for i, current_id in enumerate(ids) if current_id == chapter_id), None)
    prev_id = ids[idx - 1] if idx is not None and idx > 0 else None
    next_id = ids[idx + 1] if idx is not None and idx < len(ids) - 1 else None
    upcoming = ids[idx + 1 : idx + 1 + 3] if idx is not None else []
    return prev_id, next_id, upcoming
