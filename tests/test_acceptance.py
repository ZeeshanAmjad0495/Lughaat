"""Phase 1 acceptance check.

The gate from the project spec: take 20 known roots and require that every parsed
dictionary returns an entry for each. Runs against the built database, so it
exercises parsing, normalization, the schema and the FTS index together.

Build first:  python3 -m ingest.build
"""

from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lughat.normalize import normalize_root  # noqa: E402

DB = ROOT / "lughat.sqlite"

#: The spec names five; the rest are common triliteral roots every general lexicon
#: of this size must cover. A miss here means the segmenter dropped real content.
ACCEPTANCE_ROOTS = [
    "كتب", "ضرب", "حمد", "قرأ", "صبر",
    "علم", "سلم", "حسن", "رحم", "نظر",
    "شكر", "عدل", "فتح", "قدر", "نصر",
    "وعد", "جمع", "سمع", "حفظ", "خلق",
]


@unittest.skipUnless(DB.exists(), f"{DB.name} not built — run: python3 -m ingest.build")
class TestAcceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        cls.dicts = cls.conn.execute(
            "SELECT id, slug, died_hijri FROM dictionaries ORDER BY died_hijri"
        ).fetchall()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()

    def test_dictionaries_present(self) -> None:
        self.assertEqual([d[1] for d in self.dicts], ["al-sihah", "lisan-al-arab"])

    def test_every_dictionary_has_every_acceptance_root(self) -> None:
        missing: list[str] = []
        for dict_id, slug, _ in self.dicts:
            for root in ACCEPTANCE_ROOTS:
                n = normalize_root(root)
                hit = self.conn.execute(
                    "SELECT 1 FROM entries WHERE dict_id = ? AND root = ? LIMIT 1",
                    (dict_id, n),
                ).fetchone()
                if not hit:
                    missing.append(f"{slug}:{root}({n})")
        self.assertEqual(missing, [], f"missing entries: {missing}")

    def test_acceptance_entries_have_usable_bodies(self) -> None:
        for dict_id, slug, _ in self.dicts:
            for root in ACCEPTANCE_ROOTS:
                with self.subTest(f"{slug}:{root}"):
                    body = self.conn.execute(
                        "SELECT body FROM entries WHERE dict_id = ? AND root = ? LIMIT 1",
                        (dict_id, normalize_root(root)),
                    ).fetchone()[0]
                    self.assertGreater(len(body), 40, f"{slug}:{root} body is a stub")

    def test_hamza_variants_resolve_to_the_same_entry(self) -> None:
        # قرأ / قرا must be one root after normalization.
        a = normalize_root("قرأ")
        b = normalize_root("قرا")
        self.assertEqual(a, b)
        rows = self.conn.execute("SELECT COUNT(*) FROM entries WHERE root = ?", (a,)).fetchone()
        self.assertGreaterEqual(rows[0], 2)

    def test_fts_matches_normalized_body(self) -> None:
        rows = self.conn.execute(
            "SELECT COUNT(*) FROM entries_fts WHERE entries_fts MATCH ?", ("كتب",)
        ).fetchone()
        self.assertGreater(rows[0], 0)

    def test_fts_rowid_joins_to_entries(self) -> None:
        row = self.conn.execute(
            """SELECT e.root, e.headword FROM entries_fts f
               JOIN entries e ON e.id = f.rowid
               WHERE entries_fts MATCH ? LIMIT 1""",
            ("root:كتب",),
        ).fetchone()
        self.assertIsNotNone(row, "FTS rowid does not join to entries.id")

    def test_page_index_is_not_lossy(self) -> None:
        """al-Sihah's printed numbering restarts inside volume 1.

        `indexes.print_pg_to_pg` collapses those duplicates; our page_index must keep
        every logical page reachable.
        """
        for dict_id, slug, _ in self.dicts:
            with self.subTest(slug):
                total = self.conn.execute(
                    "SELECT COUNT(*) FROM page_index WHERE dict_id = ?", (dict_id,)
                ).fetchone()[0]
                distinct = self.conn.execute(
                    "SELECT COUNT(DISTINCT logical_page) FROM page_index WHERE dict_id = ?",
                    (dict_id,),
                ).fetchone()[0]
                self.assertEqual(total, distinct, "logical pages lost in page_index")

    def test_entries_are_ordered_by_author_death(self) -> None:
        years = [d[2] for d in self.dicts]
        self.assertEqual(years, sorted(y for y in years))

    def test_vocalized_headwords_are_present_in_lisan(self) -> None:
        """443 roots were missing while the detector required an unvocalized headword.

        turath vocalizes headwords across long stretches (`جَعَلَ:`), so these articles
        were silently glued onto whichever entry preceded them.
        """
        missing = [
            r for r in ["جعل", "جسم", "جسد", "جلب", "غضب", "نحر", "كرخ", "وهب", "عدد"]
            if not self.conn.execute(
                "SELECT 1 FROM entries e JOIN dictionaries d ON d.id = e.dict_id "
                "WHERE d.slug = 'lisan-al-arab' AND e.root = ? LIMIT 1",
                (normalize_root(r),),
            ).fetchone()
        ]
        self.assertEqual(missing, [])

    def test_final_chapter_is_segmented(self) -> None:
        """حرف الألف اللينة (68 pages, 35 headings) once collapsed into ONE row of
        232,644 characters because its colons sit on the following line."""
        n = self.conn.execute(
            "SELECT count(*) FROM entries e JOIN dictionaries d ON d.id = e.dict_id "
            "WHERE d.slug = 'lisan-al-arab' AND e.logical_page >= 8034"
        ).fetchone()[0]
        self.assertGreater(n, 15)

    def test_no_body_carries_the_editorial_apparatus(self) -> None:
        # `LIKE '%___%'` is useless here: _ is a single-char wildcard. Use instr().
        n = self.conn.execute(
            "SELECT count(*) FROM entries WHERE instr(body, '_________') > 0"
        ).fetchone()[0]
        self.assertEqual(n, 0)

    def test_editor_footnotes_are_not_searchable_as_lexicon_text(self) -> None:
        """al-Zamakhshari (d. 538 AH) matched inside al-Jawhari (d. 393 AH) because the
        modern editor's notes were indexed as if they were the lexicon."""
        hits = self.conn.execute(
            """SELECT count(*) FROM entries_fts f JOIN entries e ON e.id = f.rowid
               JOIN dictionaries d ON d.id = e.dict_id
               WHERE entries_fts MATCH 'الزمخشري' AND d.slug = 'al-sihah'"""
        ).fetchone()[0]
        self.assertEqual(hits, 0)

    def test_apparatus_is_retained_separately(self) -> None:
        self.assertGreater(
            self.conn.execute("SELECT count(*) FROM page_notes").fetchone()[0], 1000
        )

    def test_no_entry_is_implausibly_long(self) -> None:
        """A runaway body means a missed boundary, not a long article."""
        worst = self.conn.execute(
            "SELECT root, length(body) FROM entries ORDER BY length(body) DESC LIMIT 1"
        ).fetchone()
        self.assertLess(worst[1], 120_000, f"{worst[0]} body is {worst[1]} chars")

    def test_no_orphaned_rows(self) -> None:
        self.assertEqual(
            self.conn.execute(
                "SELECT count(*) FROM entries WHERE dict_id NOT IN "
                "(SELECT id FROM dictionaries)"
            ).fetchone()[0],
            0,
        )


if __name__ == "__main__":
    unittest.main()
