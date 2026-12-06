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


def test_apply_story_refreshes_epub_chapter_stats(monkeypatch, tmp_path):
    monkeypatch.setattr(normalize_chapters, "HOST_ROOT", str(tmp_path))

    conn = sqlite3.connect(":memory:")
    conn.executescript(
        "CREATE TABLE stories (id INTEGER PRIMARY KEY, total_chapters INTEGER, "
        "downloaded_chapters INTEGER, latest_downloaded_chapter INTEGER, "
        "online_chapters INTEGER, latest_online_chapter INTEGER);"
        "CREATE TABLE chapters (id INTEGER PRIMARY KEY, story_id INTEGER, chapter_number INTEGER, "
        "is_downloaded INTEGER, title TEXT, url TEXT);"
        "CREATE TABLE chapter_files (id INTEGER PRIMARY KEY, chapter_id INTEGER, "
        "file_path TEXT, format TEXT, is_canonical INTEGER);"
        "CREATE TABLE chapter_progress (id INTEGER PRIMARY KEY, chapter_id INTEGER, "
        "user_id INTEGER, page INTEGER, anchor INTEGER, updated_at TEXT);"
        "CREATE TABLE reading_progress (id INTEGER PRIMARY KEY, last_chapter_id INTEGER, "
        "furthest_chapter_id INTEGER);"
        "INSERT INTO stories VALUES (10, 0, 0, 0, 81, 81);"
        "INSERT INTO chapters VALUES (1, 10, 950, 1, 'Chapter 950', NULL);"
        "INSERT INTO chapter_files VALUES (1, 1, 'missing.html', 'html', 1);"
    )

    story = {"id": 10}
    plan = {
        "merges": [],
        "moves": [],
        "epub": 1012,
    }

    normalize_chapters.apply_story(conn, story, plan)

    assert conn.execute(
        "SELECT online_chapters, latest_online_chapter, total_chapters, downloaded_chapters "
        "FROM stories WHERE id = 10"
    ).fetchone() == (1012, 1012, 1, 1)