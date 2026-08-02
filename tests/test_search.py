"""Search pipeline tests.

The three cases the spec names explicitly — inflected forms resolving to the right
root, hamza variants matching, and fully unvowelled input working — are the first
three tests here.

Requires a built database. CAMeL Tools is optional: where a test needs real
morphological analysis it says so and skips without it, because the corpus analyzer
alone cannot resolve an inflected form it has never seen.
"""

from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lughat.analyzer.camel import CamelAnalyzer  # noqa: E402
from lughat.analyzer.corpus import CorpusAnalyzer  # noqa: E402
from lughat.search import ROOT_PREFIX, get_entry, list_dictionaries, search  # noqa: E402

DB = ROOT / "lughat.sqlite"


@unittest.skipUnless(DB.exists(), "lughat.sqlite not built — run: python3 -m ingest.build")
class SearchTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        cls.conn.row_factory = sqlite3.Row
        cls.camel = CamelAnalyzer()
        cls.corpus = CorpusAnalyzer(sqlite3.connect(f"file:{DB}?mode=ro", uri=True))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()

    def find(self, q: str, **kw):
        return search(self.conn, self.camel, self.corpus, q, **kw)

    def roots_of(self, q: str, **kw) -> list[str]:
        return [c.root for c in self.find(q, **kw).roots]


class TestSpecRequirements(SearchTestCase):
    @unittest.skipUnless(CamelAnalyzer().available, "CAMeL morphology database not installed")
    def test_inflected_form_resolves_to_its_root(self) -> None:
        """يستكتبون -> كتب, the spec's own example."""
        self.assertIn("كتب", self.roots_of("يستكتبون"))

    def test_hamza_variants_match(self) -> None:
        """أ / إ / آ / ا must all reach the same entries."""
        results = {f: {e.id for g in self.find(f).groups for e in g.entries}
                   for f in ("قرأ", "قرا", "قرآ")}
        ids = list(results.values())
        self.assertTrue(ids[0], "قرأ returned nothing")
        for other in ids[1:]:
            self.assertEqual(ids[0], other)

    def test_fully_unvowelled_input_works(self) -> None:
        for q in ("كتب", "ضرب", "حمد", "صبر", "علم"):
            with self.subTest(q):
                self.assertTrue(self.find(q).matched, f"{q} returned nothing")

    def test_vowelled_input_matches_unvowelled(self) -> None:
        self.assertEqual(self.roots_of("كِتَابٌ"), self.roots_of("كتاب"))

    def test_explicit_root_override_skips_analysis(self) -> None:
        r = self.find(f"{ROOT_PREFIX}كتب")
        self.assertTrue(r.explicit_root)
        self.assertEqual([c.root for c in r.roots], ["كتب"])
        self.assertEqual(r.roots[0].source, "literal")
        self.assertTrue(r.matched)

    def test_multiple_candidate_roots_are_all_returned(self) -> None:
        """The spec: if the analyzer returns several roots, return all of them."""
        if not self.camel.available:
            self.skipTest("CAMeL morphology database not installed")
        # باع is a hollow verb: it could be from ب.و.ع or ب.ي.ع.
        roots = self.roots_of("باع")
        self.assertGreaterEqual(len(roots), 2)
        self.assertIn("بيع", roots)

    def test_groups_are_ordered_by_author_death(self) -> None:
        years = [g.died_hijri for g in self.find("كتب").groups]
        self.assertEqual(years, sorted(y for y in years))
        self.assertGreaterEqual(len(years), 2)


class TestModes(SearchTestCase):
    def test_headword_mode_is_exact(self) -> None:
        r = self.find("كتب", mode="headword")
        self.assertTrue(r.matched)
        for g in r.groups:
            for e in g.entries:
                self.assertEqual(e.headword.strip(), "كتب")

    def test_fulltext_finds_body_terms(self) -> None:
        self.assertGreater(self.find("مكتوب", mode="fulltext").matched, 0)

    def test_fulltext_tolerates_fts5_operators(self) -> None:
        """Bare -, *, (, ), OR and NEAR are FTS5 syntax; unquoted they raise."""
        for q in ["كتب OR ضرب", "كتب-ضرب", "كتب*", "(كتب)", 'كتب"ضرب', "NEAR كتب"]:
            with self.subTest(q):
                self.find(q, mode="fulltext")  # must not raise

    def test_unknown_mode_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.find("كتب", mode="nonsense")


class TestFiltering(SearchTestCase):
    def test_dictionary_filter(self) -> None:
        r = self.find("كتب", dicts=["al-sihah"])
        self.assertEqual([g.slug for g in r.groups], ["al-sihah"])

    def test_limit_is_capped(self) -> None:
        r = self.find("كتب", mode="fulltext", limit=10_000)
        for g in r.groups:
            self.assertLessEqual(len(g.entries), 200)


class TestEdgeCases(SearchTestCase):
    def test_out_of_vocabulary_word_returns_empty_not_error(self) -> None:
        """CAMeL returns zero analyses here; `analyses[0]` would raise IndexError."""
        r = self.find("زقفونيات")
        self.assertEqual(r.matched, 0)
        self.assertEqual(r.groups, [])

    def test_empty_query(self) -> None:
        for q in ("", "   ", ROOT_PREFIX):
            with self.subTest(repr(q)):
                self.assertEqual(self.find(q).matched, 0)

    def test_non_arabic_query_is_harmless(self) -> None:
        self.find("hello world", mode="fulltext")
        self.find("!!!", mode="root")

    def test_masked_roots_are_flagged(self) -> None:
        """CALIMA writes weak radicals as '#'; expansions are speculative."""
        if not self.camel.available:
            self.skipTest("CAMeL morphology database not installed")
        cands = self.find("قرأ").roots
        self.assertTrue(any(c.masked for c in cands),
                        "expected at least one #-derived candidate for قرأ")
        for c in cands:
            if c.masked:
                self.assertLess(c.score, 1.0, "masked roots must not outrank clean ones")

    def test_unattested_candidates_never_outrank_attested_ones(self) -> None:
        """An unattested root cannot return entries, so it must not lead.

        Asserted as an ordering rather than an absolute score: a morphologically
        well-supported candidate legitimately scores above 0.5 now, so the old
        threshold was measuring the constant rather than the property.
        """
        for q in ("قرأ", "باع", "قال", "نائم"):
            with self.subTest(q):
                roots = self.find(q).roots
                if not roots or not any(c.attested for c in roots):
                    continue
                self.assertTrue(roots[0].attested, f"{q} led with an unattested root")


class TestEntryAndDictionaries(SearchTestCase):
    def test_get_entry_returns_body_and_apparatus(self) -> None:
        hit = self.find("كتب").groups[0].entries[0]
        row = get_entry(self.conn, hit.id)
        self.assertEqual(row["id"], hit.id)
        self.assertTrue(row["body"])
        self.assertIn("page_notes", row)  # may be None; the key must exist
        self.assertNotIn("_________", row["body"])

    def test_get_entry_missing(self) -> None:
        self.assertIsNone(get_entry(self.conn, 99_999_999))

    def test_list_dictionaries(self) -> None:
        ds = list_dictionaries(self.conn)
        self.assertEqual([d["slug"] for d in ds], ["al-sihah", "lisan-al-arab"])
        for d in ds:
            self.assertGreater(d["entries"], 1000)


class TestCorpusAnalyzerStandalone(SearchTestCase):
    """The corpus analyzer must work alone — it is the offline/mobile path."""

    def test_resolves_clitics_without_camel(self) -> None:
        r = search(self.conn, None, self.corpus, "وبالكتاب")
        self.assertIn("كتب", [c.root for c in r.roots])

    def test_only_proposes_attested_roots(self) -> None:
        for q in ("وبالكتاب", "الكتاب", "كتبهم", "بالضرب"):
            with self.subTest(q):
                for c in self.corpus.roots(q):
                    self.assertTrue(c.attested)
                    self.assertTrue(self.corpus.is_attested(c.root))

    def test_search_degrades_without_any_analyzer(self) -> None:
        r = search(self.conn, None, None, "كتب")
        self.assertEqual(r.roots, [])
        self.assertEqual(r.matched, 0)


if __name__ == "__main__":
    unittest.main()
