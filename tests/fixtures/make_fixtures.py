"""Regenerate parser test fixtures from the downloaded corpus.

    python3 tests/fixtures/make_fixtures.py

A fixture is a *prefix* of a real book: pages 1..N plus every heading landing on
those pages. Taking a prefix rather than an arbitrary slice keeps the fixture
internally consistent for free — logical page numbers still start at 1, and because
headings are ordered by page, the `id=toc-N` anchors inside the retained text still
index correctly into the retained headings list.

Fixtures are checked in so parsers stay testable without the 54 MB corpus.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ingest.turath import load_book  # noqa: E402

# Page counts chosen to include the front matter *and* the first real entries, so the
# fixtures exercise the front-matter cutoff rather than just the happy path.
SAMPLES = {"al-sihah": 60, "lisan-al-arab": 40}


def build(slug: str, n_pages: int) -> dict:
    book, _ = load_book(ROOT / "corpus" / slug / "raw.json")
    pages = book["pages"][:n_pages]
    headings = [h for h in book["indexes"]["headings"] if (h.get("page") or 0) <= n_pages]
    return {
        "_comment": f"First {n_pages} pages of turath book {book['meta']['id']} ({slug}).",
        "meta": {k: book["meta"][k] for k in ("id", "name") if k in book["meta"]},
        "indexes": {"headings": headings},
        "pages": pages,
    }


if __name__ == "__main__":
    out_dir = Path(__file__).parent
    for slug, n in SAMPLES.items():
        fixture = build(slug, n)
        path = out_dir / f"{slug}.pages.json"
        path.write_text(json.dumps(fixture, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"{path.name}: {n} pages, {len(fixture['indexes']['headings'])} headings, "
              f"{path.stat().st_size/1024:.0f} KB")
