#!/usr/bin/env python3
"""
Normalise chapter numbering to what the app uses now: chapter_number = position in the story's EPUB.

Every DB chapter row is matched to an EPUB position by title (EPUB parsed with the app's EpubParser):
  - row already at its position           -> kept
  - same title, position has no row       -> moved there (number + #chapter-N url), file stays where it is
  - same title, position already has one  -> duplicate: progress is carried to the kept row, the duplicate
                                             row is removed, its file is moved to _stale/ only if its text
                                             is identical to the kept row's file
  - title not in the EPUB                 -> legacy-only: left untouched and reported
No network access. Dry run unless --apply.

  cd /path/to/novelcast && .venv/bin/python normalize_chapters.py [--story-id N ...]
  systemctl stop novelcast
  cd /path/to/novelcast && .venv/bin/python normalize_chapters.py --apply [--story-id N ...]
"""
import argparse
import html
import logging
import os
import re
import shutil
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from novelcast.parser.epub_parser import EpubParser

REPO_DIR = Path(__file__).resolve().parent
_configured_db = os.environ.get("NOVELCAST_DB_PATH")
if _configured_db:
    DB_PATH = Path(_configured_db).resolve()
elif (REPO_DIR / "db" / "novelcast.db").is_file():
    DB_PATH = (REPO_DIR / "db" / "novelcast.db").resolve()
else:
    DB_PATH = (REPO_DIR / "data" / "novelcast.db").resolve()
HOST_ROOT = Path(os.environ.get("NOVELCAST_DATA_ROOT", REPO_DIR / "data")).resolve()
STALE_ROOT = Path(os.environ.get(
    "NOVELCAST_STALE_ROOT",
    REPO_DIR / "_stale" / datetime.now().strftime("%F") / "normalized",
)).resolve()
DB_ROOTS = tuple(
    Path(root).resolve()
    for root in os.environ.get("NOVELCAST_DB_ROOTS", str(REPO_DIR / "data")).split(os.pathsep)
    if root
)

CLASS_RE = re.compile(rb' class="[^"]*"')
TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
ANCHOR_RE = re.compile(r"#chapter-\d+$")

logging.getLogger("novelcast").setLevel(logging.ERROR)


def host(p):
    if not p:
        return p

    source = Path(p)
    for root in DB_ROOTS:
        try:
            relative = source.relative_to(root)
            return str(HOST_ROOT / relative)
        except ValueError:
            continue
    return p


def norm_title(t):
    return WS_RE.sub(" ", (t or "").strip()).casefold()


def norm_text(s):
    return WS_RE.sub(" ", html.unescape(TAG_RE.sub(" ", s))).strip().casefold()


def read_bytes(path):
    try:
        return Path(path).read_bytes()
    except OSError:
        return None


def same_content(path_a, path_b):
    a, b = read_bytes(path_a), read_bytes(path_b)
    if a is None or b is None:
        return False
    if CLASS_RE.sub(b"", a) == CLASS_RE.sub(b"", b):
        return True
    ta = norm_text(a.decode("utf-8", "ignore"))
    return bool(ta) and ta == norm_text(b.decode("utf-8", "ignore"))


def file_matches_epub(path, chapter):
    b = read_bytes(path)
    if b is None:
        return False
    et = norm_text(chapter["content"])
    return bool(et) and et in norm_text(b.decode("utf-8", "ignore"))


def managed_file(path):
    if not path:
        return False
    root = Path(HOST_ROOT).resolve()
    source = Path(host(path)).resolve()
    return root in source.parents and source.is_file()


def prune_duplicate_html_files(conn, story_id, stash):
    removed = 0
    chapter_ids = conn.execute("SELECT id FROM chapters WHERE story_id = ?", (story_id,)).fetchall()
    for (chapter_id,) in chapter_ids:
        canonical = conn.execute(
            "SELECT file_path FROM chapter_files WHERE chapter_id = ? AND format = 'html' "
            "AND is_canonical = 1 ORDER BY id DESC LIMIT 1", (chapter_id,)
        ).fetchone()
        if not canonical or not managed_file(canonical[0]):
            continue

        canonical_path = Path(host(canonical[0])).resolve()
        for file_id, file_path in conn.execute(
            "SELECT id, file_path FROM chapter_files WHERE chapter_id = ? AND format = 'html' "
            "AND is_canonical = 0", (chapter_id,)
        ).fetchall():
            source = Path(host(file_path)).resolve()
            if source == canonical_path:
                conn.execute("DELETE FROM chapter_files WHERE id = ?", (file_id,))
                removed += 1
            elif managed_file(file_path) and same_content(source, canonical_path):
                conn.execute("DELETE FROM chapter_files WHERE id = ?", (file_id,))
                stash.append(file_path)
                removed += 1
    return removed


def app_running():
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if b"novelcast.main" in Path(f"/proc/{pid}/cmdline").read_bytes():
                return True
        except OSError:
            continue
    return False


def load_rows(conn, sid):
    out = []
    for r in conn.execute(
        "SELECT c.id, c.chapter_number AS num, c.title, c.url, c.is_downloaded AS dl, "
        "(SELECT cf.file_path FROM chapter_files cf WHERE cf.chapter_id = c.id AND cf.is_canonical = 1 "
        " ORDER BY cf.id DESC LIMIT 1) AS fp "
        "FROM chapters c WHERE c.story_id = ? ORDER BY c.id", (sid,)):
        d = dict(r)
        d["path"] = host(d["fp"]) if d["fp"] else None
        out.append(d)
    return out


def plan_story(conn, parser, story):
    plan = {"skip": None}
    local = host(story["local_path"]) if story["local_path"] else None
    if not local or not os.path.isdir(local):
        plan["skip"] = f"folder not found: {local}"
        return plan
    epubs = sorted(Path(local).glob("*.epub"))
    if not epubs:
        plan["skip"] = "no epub in story folder"
        return plan
    try:
        chapters = parser.extract(epubs[0])
    except Exception as e:  # noqa: BLE001
        plan["skip"] = f"epub parse failed: {e}"
        return plan
    if not chapters:
        plan["skip"] = "epub has no chapters"
        return plan
    if len(chapters) != story["online_chapters"]:
        plan["skip"] = (f"epub gives {len(chapters)} chapters but stories.online_chapters="
                        f"{story['online_chapters']} (patterns differ from the app's?)")
        return plan

    rows = load_rows(conn, story["id"])
    emap = {c["number"]: c for c in chapters}
    by_title = defaultdict(list)
    for c in chapters:
        by_title[norm_title(c["title"])].append(c["number"])

    anchor = {}
    for r in rows:
        p = r["num"]
        if p in emap and p not in anchor and norm_title(r["title"]) == norm_title(emap[p]["title"]):
            anchor[p] = r
    anchor_ids = {a["id"] for a in anchor.values()}

    merges, moves, legacy, ambiguous = [], [], [], []
    for r in rows:
        if r["id"] in anchor_ids:
            continue
        cands = by_title.get(norm_title(r["title"]), [])
        if not cands:
            legacy.append(r)
            continue
        free = [p for p in cands if p not in anchor]
        if free:
            if len(free) == 1:
                p = free[0]
            else:
                hits = [q for q in free if r["path"] and file_matches_epub(r["path"], emap[q])]
                if len(hits) != 1:
                    ambiguous.append(r)
                    continue
                p = hits[0]
            anchor[p] = r
            moves.append((r, p))
            continue
        same = [q for q in cands
                if r["path"] and anchor[q]["path"] and same_content(r["path"], anchor[q]["path"])]
        if same:
            merges.append((r, anchor[same[0]]))
        else:
            legacy.append(r)  # same title as an epub chapter but different text: keep

    # never create two rows with the same chapter_number
    merged_ids = {l["id"] for l, _ in merges}
    moving = {r["id"]: p for r, p in moves}
    blocked = []
    while True:
        occupants = defaultdict(list)
        for r in rows:
            if r["id"] not in merged_ids:
                occupants[moving.get(r["id"], r["num"])].append(r["id"])
        clash = {rid for ids in occupants.values() if len(ids) > 1 for rid in ids if rid in moving}
        if not clash:
            break
        for r, p in moves:
            if r["id"] in clash:
                blocked.append(r)
                moving.pop(r["id"], None)
    moves = [(r, p) for r, p in moves if r["id"] in moving]

    prog = 0
    if merges:
        q = ",".join(str(l["id"]) for l, _ in merges)
        prog = conn.execute(f"SELECT count(*) FROM chapter_progress WHERE chapter_id IN ({q})").fetchone()[0]
        prog += conn.execute(
            f"SELECT count(*) FROM reading_progress WHERE last_chapter_id IN ({q}) OR furthest_chapter_id IN ({q})"
        ).fetchone()[0]

    plan.update(
        rows=len(rows), epub=len(chapters),
        ok=sum(1 for p, r in anchor.items() if r["num"] == p),
        merges=merges, moves=moves, legacy=legacy, ambiguous=ambiguous, blocked=blocked,
        gaps=[p for p in sorted(emap) if p not in occupants], prog=prog,
    )
    return plan


def apply_story(conn, story, plan, include_moves=False):
    sid = story["id"]
    stash = []
    conn.execute("BEGIN IMMEDIATE")
    try:
        for loser, keeper in plan["merges"]:
            L, A = loser["id"], keeper["id"]
            for pr in conn.execute(
                    "SELECT id, user_id, page, anchor, updated_at FROM chapter_progress WHERE chapter_id = ?",
                    (L,)).fetchall():
                ex = conn.execute(
                    "SELECT id, updated_at FROM chapter_progress WHERE chapter_id = ? AND user_id = ?",
                    (A, pr["user_id"])).fetchone()
                if ex is None:
                    conn.execute("UPDATE chapter_progress SET chapter_id = ? WHERE id = ?", (A, pr["id"]))
                else:
                    if pr["updated_at"] > ex["updated_at"]:
                        conn.execute(
                            "UPDATE chapter_progress SET page = ?, anchor = ?, updated_at = ? WHERE id = ?",
                            (pr["page"], pr["anchor"], pr["updated_at"], ex["id"]))
                    conn.execute("DELETE FROM chapter_progress WHERE id = ?", (pr["id"],))
            conn.execute("UPDATE reading_progress SET last_chapter_id = ? WHERE last_chapter_id = ?", (A, L))
            conn.execute("UPDATE reading_progress SET furthest_chapter_id = ? WHERE furthest_chapter_id = ?", (A, L))
            if loser["dl"]:
                conn.execute("UPDATE chapters SET is_downloaded = 1 WHERE id = ?", (A,))

            a_paths = {f["file_path"] for f in conn.execute(
                "SELECT file_path FROM chapter_files WHERE chapter_id = ?", (A,))}
            l_canon = loser["fp"]
            for f in conn.execute("SELECT id, file_path FROM chapter_files WHERE chapter_id = ?", (L,)).fetchall():
                if f["file_path"] == l_canon or f["file_path"] in a_paths:
                    conn.execute("DELETE FROM chapter_files WHERE id = ?", (f["id"],))
                    if f["file_path"] == l_canon:
                        stash.append(f["file_path"])
                else:
                    conn.execute("UPDATE chapter_files SET chapter_id = ?, is_canonical = 0 WHERE id = ?",
                                 (A, f["id"]))
                    a_paths.add(f["file_path"])
            conn.execute("DELETE FROM chapters WHERE id = ?", (L,))

        if include_moves:
            # Free the URLs first, then assign the final ones.
            for r, p in plan["moves"]:
                if r["url"]:
                    conn.execute("UPDATE chapters SET url = ? WHERE id = ?", (f"{r['url']}~moving-{r['id']}", r["id"]))
            for r, p in plan["moves"]:
                url = ANCHOR_RE.sub(f"#chapter-{p}", r["url"]) if r["url"] and ANCHOR_RE.search(r["url"]) else r["url"]
                conn.execute("UPDATE chapters SET chapter_number = ?, url = ? WHERE id = ?", (p, url, r["id"]))

        duplicate_files = prune_duplicate_html_files(conn, sid, stash)

        conn.execute(
            "UPDATE stories SET "
            "total_chapters = (SELECT count(*) FROM chapters WHERE story_id = :s), "
            "downloaded_chapters = (SELECT count(*) FROM chapters WHERE story_id = :s AND is_downloaded = 1), "
            "latest_downloaded_chapter = (SELECT max(chapter_number) FROM chapters "
            "WHERE story_id = :s AND is_downloaded = 1) WHERE id = :s", {"s": sid})
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise

    moved = 0
    referenced = {
        str(Path(host(row[0])).resolve())
        for row in conn.execute("SELECT file_path FROM chapter_files").fetchall()
    }
    root = Path(HOST_ROOT).resolve()
    for fp in sorted(set(stash)):
        src = Path(host(fp)).resolve()
        if str(src) in referenced or root not in src.parents or not src.is_file():
            continue
        dst = Path(STALE_ROOT) / src.relative_to(root)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            stem, suffix = dst.stem, dst.suffix
            index = 2
            while dst.exists():
                dst = dst.with_name(f"{stem}_{index}{suffix}")
                index += 1
        shutil.move(str(src), str(dst))
        moved += 1
    return moved, duplicate_files


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--story-id", type=int, action="append")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--renumber", action="store_true",
                    help="also apply title-matched chapter-number moves (review dry run carefully)")
    ap.add_argument("--db-path", type=Path,
                    help="SQLite database path (default: NOVELCAST_DB_PATH or REPO_DIR/db/novelcast.db)")
    ap.add_argument("--data-root", type=Path,
                    help="directory containing story data (default: NOVELCAST_DATA_ROOT or REPO_DIR/data)")
    ap.add_argument("--stale-root", type=Path,
                    help="directory for archived duplicate files")
    ap.add_argument("--db-root", type=Path, action="append",
                    help="database path prefix to map into --data-root (repeatable)")
    args = ap.parse_args()

    global DB_PATH, HOST_ROOT, STALE_ROOT, DB_ROOTS
    if args.db_path:
        DB_PATH = args.db_path.resolve()
    if args.data_root:
        HOST_ROOT = args.data_root.resolve()
    if args.stale_root:
        STALE_ROOT = args.stale_root.resolve()
    if args.db_root:
        DB_ROOTS = tuple(root.resolve() for root in args.db_root)

    if args.apply and app_running():
        sys.exit("NovelCast is running. Stop it first: systemctl stop novelcast")

    conn = sqlite3.connect(DB_PATH, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")

    patterns = [r[0] for r in conn.execute("SELECT pattern FROM chapter_patterns WHERE enabled = 1 ORDER BY id")]
    parser = EpubParser(patterns=patterns)
    print(f"{len(patterns)} enabled chapter patterns loaded from the DB")

    sql = "SELECT id, title, local_path, online_chapters FROM stories"
    params = []
    if args.story_id:
        sql += " WHERE id IN (%s)" % ",".join("?" * len(args.story_id))
        params = args.story_id
    stories = conn.execute(sql + " ORDER BY id", params).fetchall()

    plans = []
    print(f"\n{'id':>3} {'rows':>5} {'epub':>5} {'ok':>5} {'merge':>5} {'move':>4} {'legacy':>6} "
          f"{'ambig':>5} {'block':>5} {'gaps':>5} {'prog':>4}  title")
    for s in stories:
        pl = plan_story(conn, parser, s)
        plans.append((s, pl))
        title = (s["title"] or "")[:38]
        if pl["skip"]:
            print(f"{s['id']:>3} {'':>5} {'':>5} {'':>5} {'':>5} {'':>4} {'':>6} {'':>5} {'':>5} {'':>5} {'':>4}  "
                  f"{title}  SKIPPED: {pl['skip']}")
            continue
        print(f"{s['id']:>3} {pl['rows']:>5} {pl['epub']:>5} {pl['ok']:>5} {len(pl['merges']):>5} "
              f"{len(pl['moves']):>4} {len(pl['legacy']):>6} {len(pl['ambiguous']):>5} {len(pl['blocked']):>5} "
              f"{len(pl['gaps']):>5} {pl['prog']:>4}  {title}")

    print("\nmerge = duplicate rows removed, move = rows renumbered to their epub position, "
          "legacy = title not in epub (untouched),\nambig/block = could not be placed safely (untouched), "
          "gaps = epub positions with no row (the next sync fills them), prog = progress rows carried over")
    for s, pl in plans:
        if pl["skip"]:
            continue
        for label, items in (("legacy-only", pl["legacy"]), ("ambiguous", pl["ambiguous"]),
                             ("move blocked by another row at that number", pl["blocked"])):
            if items:
                print(f"\n  story {s['id']} {label}: {len(items)} (first 6)")
                for r in items[:6]:
                    print(f"      id {r['id']} #{r['num']} {r['title']!r}")
        for r, p in pl["moves"][:3]:
            print(f"  story {s['id']} example move: id {r['id']} #{r['num']} -> #{p} {r['title']!r}")
        for l, k in pl["merges"][:3]:
            print(f"  story {s['id']} example merge: id {l['id']} #{l['num']} into id {k['id']} #{k['num']} {l['title']!r}")

    if not args.apply:
        print("\nDry run only. Nothing was changed.")
        if not args.renumber:
            print("Apply defaults to exact duplicate merges and identical HTML cleanup; "
                  "renumbering requires --renumber --apply.")
        return

    bak_path = str(DB_PATH.parent / f"novelcast-before-normalize-{datetime.now():%F-%H%M%S-%f}.db")
    bak = sqlite3.connect(bak_path)
    conn.backup(bak)
    bak.close()
    print(f"\nBackup: {bak_path}")
    for s, pl in plans:
        if pl["skip"]:
            continue
        try:
            moved, duplicate_files = apply_story(conn, s, pl, include_moves=args.renumber)
            renumbered = len(pl["moves"]) if args.renumber else 0
            print(f"story {s['id']}: merged {len(pl['merges'])}, renumbered {renumbered}, "
                  f"removed {duplicate_files} duplicate HTML record(s), "
                  f"archived {moved} file(s) under {STALE_ROOT}")
        except Exception as e:  # noqa: BLE001
            print(f"story {s['id']}: FAILED, rolled back: {e}")
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    print("integrity:", conn.execute("PRAGMA integrity_check").fetchone()[0])


if __name__ == "__main__":
    main()
