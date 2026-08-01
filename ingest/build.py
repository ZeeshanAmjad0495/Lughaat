"""Build the corpus SQLite database from downloaded turath dumps.

    python3 -m ingest.build [--db lughat.sqlite] [--only SLUG]

Idempotent: rebuilds every requested dictionary from scratch so a parser change is
always fully reflected. The corpus is static, so the FTS index is populated in bulk
rather than through triggers.
"""

from __future__ import annotations

import argparse
import importlib
import sqlite3
import time
from pathlib import Path

from lughat.dictionaries import REGISTRY, DictionaryMeta
from lughat.normalize import normalize
from ingest.parsers.base import PageStream, printed_page_index
from ingest.turath import load_book

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "lughat" / "schema.sql"


def connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    # 64 KiB pages measurably shrink the table (1.05x vs 1.19x of text at 4 KiB).
    # Must be set before any table exists to take effect.
    conn.execute("PRAGMA page_size = 65536")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    return conn


def build_one(conn: sqlite3.Connection, meta: DictionaryMeta, raw: Path) -> dict:
    module = importlib.import_module(f"ingest.parsers.{meta.parser}")
    book, unknown_keys = load_book(raw)
    if unknown_keys:
        print(f"  ! unexpected obfuscated keys: {unknown_keys}")

    started = time.monotonic()
    entries, report = module.parse(book)

    cur = conn.cursor()

    # Resolve the existing id and clear its children FIRST. Deleting the dictionaries
    # row before re-inserting would mint a NEW rowid, leaving every prior entry and FTS
    # row orphaned — a rebuild silently doubled the corpus (14,550 -> 29,100) and
    # returned every search result twice.
    row = cur.execute("SELECT id FROM dictionaries WHERE slug = ?", (meta.slug,)).fetchone()
    dict_id = row[0] if row else None

    if dict_id is not None:
        cur.execute(
            "DELETE FROM entries_fts WHERE rowid IN (SELECT id FROM entries WHERE dict_id = ?)",
            (dict_id,),
        )
        cur.execute("DELETE FROM entries WHERE dict_id = ?", (dict_id,))
        cur.execute("DELETE FROM page_index WHERE dict_id = ?", (dict_id,))
        cur.execute("DELETE FROM page_notes WHERE dict_id = ?", (dict_id,))

    cur.execute(
        """INSERT OR REPLACE INTO dictionaries
           (id, slug, title_ar, title_en, author, died_hijri, language, book_id, source)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (dict_id, meta.slug, meta.title_ar, meta.title_en, meta.author,
         meta.died_hijri, meta.language, meta.book_id, meta.source),
    )
    dict_id = dict_id if dict_id is not None else cur.lastrowid

    rows = [
        (dict_id, e.root, e.headword, normalize(e.headword), e.body,
         e.vol, e.page, e.logical_page, e.breadcrumb)
        for e in entries
    ]
    cur.executemany(
        """INSERT INTO entries
           (dict_id, root, headword, headword_norm, body, vol, page, logical_page, breadcrumb)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        rows,
    )

    first_id = cur.execute(
        "SELECT MIN(id) FROM entries WHERE dict_id = ?", (dict_id,)
    ).fetchone()[0]
    cur.executemany(
        "INSERT INTO entries_fts (rowid, root, headword_norm, body_norm) VALUES (?, ?, ?, ?)",
        [
            (first_id + i, e.root, normalize(e.headword), normalize(e.body))
            for i, e in enumerate(entries)
        ],
    )

    cur.executemany(
        "INSERT INTO page_index (dict_id, vol, printed_page, logical_page) VALUES (?, ?, ?, ?)",
        [(dict_id, v, p, lp) for v, p, lp in printed_page_index(book)],
    )

    stream = PageStream(book)
    cur.executemany(
        "INSERT INTO page_notes (dict_id, logical_page, notes) VALUES (?, ?, ?)",
        [(dict_id, lp, note) for lp, note in sorted(stream.notes.items())],
    )

    # Integrity assertions. Each of these has already been violated once: a rebuild
    # orphaned 14,550 rows and doubled every search result, and nothing failed.
    orphans = cur.execute(
        "SELECT count(*) FROM entries WHERE dict_id NOT IN (SELECT id FROM dictionaries)"
    ).fetchone()[0]
    n_entries = cur.execute("SELECT count(*) FROM entries").fetchone()[0]
    n_fts = cur.execute("SELECT count(*) FROM entries_fts").fetchone()[0]
    misaligned = cur.execute(
        """SELECT count(*) FROM entries_fts f JOIN entries e ON e.id = f.rowid
           WHERE f.root <> e.root"""
    ).fetchone()[0]
    if orphans or n_entries != n_fts or misaligned:
        conn.rollback()
        raise RuntimeError(
            f"integrity check failed: orphans={orphans} entries={n_entries} "
            f"fts={n_fts} misaligned_rowids={misaligned}"
        )
    conn.commit()

    return {
        "slug": meta.slug,
        "dict_id": dict_id,
        "entries": len(entries),
        "report": report,
        "seconds": round(time.monotonic() - started, 1),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, default=ROOT / "lughat.sqlite")
    ap.add_argument("--only", action="append", help="build only these slugs")
    args = ap.parse_args()

    targets = [d for d in REGISTRY if not args.only or d.slug in args.only]
    conn = connect(args.db)
    for meta in targets:
        raw = ROOT / "corpus" / meta.slug / "raw.json"
        if not raw.exists():
            print(f"{meta.slug}: SKIP (no {raw.relative_to(ROOT)}) — run ingest.turath first")
            continue
        print(f"{meta.slug}: parsing…")
        result = build_one(conn, meta, raw)
        print(f"  {result['report'].summary()}  [{result['seconds']}s]")

    conn.execute("INSERT INTO entries_fts(entries_fts) VALUES ('optimize')")
    # Without stats the planner ignores idx_entries_headword and full-scans: headword
    # mode measured 4.7x slower and +535 MB peak RSS under concurrency.
    conn.execute("ANALYZE")
    conn.commit()
    conn.execute("VACUUM")
    conn.close()
    size = args.db.stat().st_size
    print(f"\n{args.db.name}: {size/1e6:.1f} MB")


if __name__ == "__main__":
    main()
