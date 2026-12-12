# novelcast/utils/chapter_labels.py

import re
from collections.abc import Iterable
from re import Pattern

_NUMERIC_LABEL_RE = re.compile(r"\d+(?:\.\d+)*")


def extract_chapter_label(title: str | None, patterns: Iterable[Pattern]) -> str | None:
    if not title:
        return None

    for pattern in patterns:
        match = pattern.search(title)
        if not match:
            continue

        candidates = [match.groupdict().get("number"), *match.groups()]
        for candidate in candidates:
            if candidate and _NUMERIC_LABEL_RE.fullmatch(candidate.strip()):
                return candidate.strip()

    return None
