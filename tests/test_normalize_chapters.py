import sqlite3

import normalize_chapters


def test_prune_duplicate_html_files_keeps_different_content(monkeypatch, tmp_path):
    monkeypatch.setattr(normalize_chapters, "HOST_ROOT", str(tmp_path))
    story_dir = tmp_path / "story"
    story_dir.mkdir()
    canonical = story_dir / "chapter-current.html"
    duplicate = story_dir / "chapter-old.html"
    different = story_dir / "chapter-not-the-same.html"
    canonical.write_text("<p>same chapter</p>", encoding="utf-8")
    duplicate.write_text("<p>same chapter</p>", encoding="utf-8")
    different.write_text("<p>different chapter</p>", encoding="utf-8")

    conn = sqlite3.connect(":memory:")
    conn.executescript(
        "CREATE TABLE chapters (id INTEGER PRIMARY KEY, story_id INTEGER);"
        "CREATE TABLE chapter_files (id INTEGER PRIMARY KEY, chapter_id INTEGER, "
        "file_path TEXT, format TEXT, is_canonical INTEGER);"
        "INSERT INTO chapters VALUES (1, 10);"
    )
    conn.executemany(
        "INSERT INTO chapter_files VALUES (?, 1, ?, 'html', ?)",
        [
            (1, str(canonical), 1),
            (2, str(duplicate), 0),
            (3, str(different), 0),
            (4, str(canonical), 0),
        ],
    )
    stash = []

    removed = normalize_chapters.prune_duplicate_html_files(conn, 10, stash)

    assert removed == 2
    assert stash == [str(duplicate)]
    assert duplicate.exists()
    assert conn.execute("SELECT id FROM chapter_files ORDER BY id").fetchall() == [(1,), (3,)]
    conn.close()