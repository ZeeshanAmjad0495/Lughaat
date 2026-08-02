"""Guard the measured root-resolution accuracy against regression.

The numbers here are floors, not targets. They exist because the previous benchmark
fed each entry's own headword back to the analyzer — `normalize_root(headword) == root`
holds for every entry, so it scored 100% while testing nothing. Anything that cannot
fail is not a guard.

Full measurement, including the held-out set:  .venv/bin/python -m bench.root_recall
"""

from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bench.root_recall import CURATED  # noqa: E402
from lughat.analyzer.camel import CamelAnalyzer  # noqa: E402
from lughat.analyzer.corpus import CorpusAnalyzer  # noqa: E402
from lughat.search import morphological_support, search  # noqa: E402

DB = ROOT / "lughat.sqlite"


@unittest.skipUnless(DB.exists(), "lughat.sqlite not built")
class TestRootResolution(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        cls.conn.row_factory = sqlite3.Row
        cls.camel = CamelAnalyzer()
        cls.corpus = CorpusAnalyzer(sqlite3.connect(f"file:{DB}?mode=ro", uri=True))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()

    def _ranked(self, surface: str, with_camel: bool = True) -> list[str]:
        analyzer = self.camel if with_camel else None
        return [c.root for c in search(self.conn, analyzer, self.corpus, surface).roots]

    def test_curated_top1_accuracy(self) -> None:
        if not self.camel.available:
            self.skipTest("CAMeL morphology database not installed")
        hits = sum(
            1 for surface, gold, _ in CURATED
            if (r := self._ranked(surface)) and r[0] == gold
        )
        rate = hits / len(CURATED)
        self.assertGreaterEqual(rate, 0.85, f"top-1 fell to {rate:.1%}")

    def test_curated_correct_root_is_always_offered(self) -> None:
        """The spec's promise: several roots come back and the reader picks. That is
        only true if the right one is in the list at all."""
        if not self.camel.available:
            self.skipTest("CAMeL morphology database not installed")
        missing = [
            (s, gold) for s, gold, _ in CURATED if gold not in self._ranked(s)
        ]
        self.assertEqual(missing, [])

    def test_corpus_analyzer_alone_holds_up(self) -> None:
        """The CAMeL-less fallback. Measured at 76.7%; floored well below that."""
        hits = sum(
            1 for surface, gold, _ in CURATED
            if (r := self._ranked(surface, with_camel=False)) and r[0] == gold
        )
        self.assertGreaterEqual(hits / len(CURATED), 0.70)


class TestMorphologicalSupport(unittest.TestCase):
    """The prior that fixed hollow verbs. Each case was a measured top-1 miss."""

    def test_hollow_past_tense(self) -> None:
        self.assertEqual(morphological_support("قول", "قال"), 1.0)
        self.assertEqual(morphological_support("بيع", "باع"), 1.0)

    def test_hollow_active_participle_keeps_its_hamza_carrier(self) -> None:
        """normalize() folds أ/إ/آ but leaves ئ alone, so قائل stays قائل — matching
        only قايل scored every one of these zero."""
        self.assertEqual(morphological_support("قول", "قائل"), 1.0)
        self.assertEqual(morphological_support("نوم", "نائم"), 1.0)

    def test_assimilated_initial_waw_drops(self) -> None:
        self.assertEqual(morphological_support("وعد", "يعد"), 1.0)
        self.assertEqual(morphological_support("وصل", "صله"), 1.0)

    def test_geminate_collapse_is_equality_not_suffix(self) -> None:
        """An `endswith` test made وعد "support" ع.د.د, because وعد ends in عد."""
        self.assertEqual(morphological_support("مدد", "مد"), 0.9)
        self.assertEqual(morphological_support("عدد", "وعد"), 0.0)

    def test_reduplicated_quadriliteral(self) -> None:
        self.assertEqual(morphological_support("وسس", "وسوس"), 1.0)

    def test_unrelated_root_scores_zero(self) -> None:
        self.assertEqual(morphological_support("كتب", "ضرب"), 0.0)
        self.assertEqual(morphological_support("", "كتب"), 0.0)


@unittest.skipUnless(DB.exists(), "lughat.sqlite not built")
class TestRootPlausibility(unittest.TestCase):
    def test_no_bare_section_letters_became_roots(self) -> None:
        """25 باب headings (ب، ت، ث …) were being filed as roots, inflating the count.
        Only ا survives — it is a genuine entry in the final particle chapter."""
        # Scoped to Lisan: al-Sihah genuinely prints single-letter headwords in
        # brackets (`[آ]`, `[و]`, `[م]`) and the parser accepts them on purpose.
        conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        singles = {
            r[0] for r in conn.execute(
                """SELECT DISTINCT e.root FROM entries e JOIN dictionaries d
                   ON d.id = e.dict_id
                   WHERE d.slug = 'lisan-al-arab' AND length(e.root) = 1"""
            )
        }
        conn.close()
        self.assertEqual(singles, {"ا"})

    def test_no_definite_article_words_became_roots(self) -> None:
        """الاصمعي and الكسائي are names, not roots. Short ال-initial roots (ألب, ألف)
        are genuine, so the cut is on length."""
        conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        bad = [
            r[0] for r in conn.execute(
                """SELECT DISTINCT e.root FROM entries e JOIN dictionaries d
                   ON d.id = e.dict_id
                   WHERE d.slug = 'lisan-al-arab'
                     AND e.root LIKE 'ال%' AND length(e.root) >= 5"""
            )
        ]
        conn.close()
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
