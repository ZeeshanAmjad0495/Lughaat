"""Regression tests for defects found by the Phase 2 audit.

Each test names the behaviour that shipped broken. Several of these were not merely
mis-ranked — the correct root was *deleted* before the user could see it, which no
amount of "the UI lets you pick" can rescue.
"""

from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lughat.analyzer import RootCandidate, merge  # noqa: E402
from lughat.analyzer.camel import MIN_RADICALS, CamelAnalyzer  # noqa: E402
from lughat.analyzer.corpus import CorpusAnalyzer  # noqa: E402
from lughat.search import search  # noqa: E402

DB = ROOT / "lughat.sqlite"


@unittest.skipUnless(DB.exists(), "lughat.sqlite not built")
class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        cls.conn.row_factory = sqlite3.Row
        cls.camel = CamelAnalyzer()
        cls.corpus = CorpusAnalyzer(sqlite3.connect(f"file:{DB}?mode=ro", uri=True))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()

    def find(self, q, **kw):
        return search(self.conn, self.camel, self.corpus, q, **kw)


class TestMergeDoesNotDeleteCamelRoots(Base):
    """merge() relabelled a CAMeL root as 'stripped'; the confidence gate then
    dropped it. يقرأ lost قرا and returned قرر ('to be cold')."""

    def test_source_is_the_union_not_the_winner(self) -> None:
        out = merge(
            [RootCandidate(0.4, "كتب", "camel")],
            [RootCandidate(0.9, "كتب", "stripped", attested=True)],
        )
        self.assertEqual(len(out), 1)
        self.assertIn("camel", out[0].source)
        self.assertIn("stripped", out[0].source)
        self.assertEqual(out[0].score, 0.9)

    def test_camel_backed_root_survives_the_gate(self) -> None:
        if not self.camel.available:
            self.skipTest("CAMeL not installed")
        self.assertIn("قرا", [c.root for c in self.find("يقرأ").roots])

    def test_assimilated_roots_survive(self) -> None:
        if not self.camel.available:
            self.skipTest("CAMeL not installed")
        for q, want in (("يعد", "وعد"), ("عدة", "وعد")):
            with self.subTest(q):
                self.assertIn(want, [c.root for c in self.find(q).roots])


class TestSingleLetterRootsAreRejected(Base):
    """CALIMA emits single letters and clitics in its root field. They are attested
    corpus roots (Lisan has an article on the letter hāʾ), so they came back at score
    1.0: هذه returned that article, أوائله the one on lām."""

    def test_min_radicals_enforced(self) -> None:
        self.assertGreaterEqual(MIN_RADICALS, 3)
        if not self.camel.available:
            self.skipTest("CAMeL not installed")
        for q in ("هذه", "أوائله", "من", "الذي"):
            with self.subTest(q):
                for c in self.camel.roots(q):
                    self.assertGreaterEqual(len(c.root), MIN_RADICALS)


class TestMaskedRadicalCap(Base):
    """The cap was 2, on the false premise that more blew up combinatorially. Exactly
    one class has three (#.#.#) and it carries آية, أوى, مأوى and the letter names."""

    def test_three_mask_class_is_expanded(self) -> None:
        if not self.camel.available:
            self.skipTest("CAMeL not installed")
        self.assertTrue(self.camel._expand("#.#.#"), "#.#.# must expand")

    def test_aya_does_not_resolve_to_a_bare_letter(self) -> None:
        if not self.camel.available:
            self.skipTest("CAMeL not installed")
        roots = [c.root for c in self.find("آية").roots]
        self.assertTrue(roots)
        self.assertNotIn("ه", roots)


class TestCorpusAnalyzerShapeRules(Base):
    """`if stem == surface: continue` made every shape rule unreachable for words with
    no strippable affix — every faaʿil participle returned nothing."""

    def test_no_affix_surfaces_resolve(self) -> None:
        for q, want in [("عالم", "علم"), ("راكب", "ركب"), ("صابر", "صبر"),
                        ("طالب", "طلب"), ("حامد", "حمد"), ("كتاب", "كتب")]:
            with self.subTest(q):
                self.assertEqual(self.corpus.roots(q)[0].root, want)

    def test_geminate_roots(self) -> None:
        """No gemination rule existed; rule 4c supplied wrong hollow roots instead,
        missing 383 of 460 geminate roots on the offline path."""
        for q, want in [("الحل", "حلل"), ("الشق", "شقق"), ("المد", "مدد")]:
            with self.subTest(q):
                self.assertEqual(self.corpus.roots(q)[0].root, want)

    def test_reduplicated_quadriliterals(self) -> None:
        """Both lexica file زلزل under زلل. Previously returned zero results."""
        for q in ("زلزل", "الزلزلة"):
            with self.subTest(q):
                self.assertEqual(self.corpus.roots(q)[0].root, "زلل")
                self.assertTrue(self.find(q).matched)

    def test_weak_letters_respelled(self) -> None:
        """ماء is written with ا and ء but its root is موه — never proposed before."""
        self.assertEqual(self.corpus.roots("ماء")[0].root, "موه")

    def test_definite_article_alif_is_not_dropped(self) -> None:
        """Rule 4a dropped a word-initial alef, turning المد into لمد."""
        self.assertEqual(self.corpus.roots("المد")[0].root, "مدد")

    def test_ties_break_on_corpus_weight_not_the_alphabet(self) -> None:
        """بوع ('a fathom', 949 chars) beat بيع ('selling', 13,160) on codepoint order."""
        self.assertEqual(self.corpus.roots("باع")[0].root, "بيع")


class TestResponseContract(Base):
    """`total` counted rows RETURNED under a name meaning rows MATCHING: 10,649
    matches for قال were reported as 400, with silent per-dictionary truncation."""

    def test_matched_is_the_true_count(self) -> None:
        r = self.find("قال", mode="fulltext", limit=50)
        true_count = self.conn.execute(
            "SELECT count(*) FROM entries_fts WHERE entries_fts MATCH ?", ('"قال"',)
        ).fetchone()[0]
        self.assertEqual(r.matched, true_count)
        self.assertGreater(r.matched, r.returned)
        self.assertTrue(r.truncated)

    def test_matched_is_independent_of_limit(self) -> None:
        counts = {n: self.find("قال", mode="fulltext", limit=n).matched
                  for n in (1, 10, 50, 200)}
        self.assertEqual(len(set(counts.values())), 1, counts)

    def test_per_group_truncation_is_reported(self) -> None:
        r = self.find("قال", mode="fulltext", limit=5)
        for g in r.groups:
            with self.subTest(g.slug):
                self.assertTrue(g.truncated)
                self.assertGreater(g.matched, len(g.entries))

    def test_offset_pages_through_results(self) -> None:
        a = self.find("قال", mode="fulltext", limit=5)
        b = self.find("قال", mode="fulltext", limit=5, offset=5)
        ids_a = {e.id for g in a.groups for e in g.entries}
        ids_b = {e.id for g in b.groups for e in g.entries}
        self.assertTrue(ids_a)
        self.assertTrue(ids_b)
        self.assertFalse(ids_a & ids_b, "offset returned overlapping rows")

    def test_untruncated_result_is_not_flagged(self) -> None:
        r = self.find("جذر:كتب")
        self.assertFalse(r.truncated)
        self.assertEqual(r.returned, r.matched)


class TestResultOrdering(Base):
    """Ordering by page alone put an entry from a lower-ranked root first in 16 of 43
    multi-root queries — بكى opened on كيا ('to shrink from')."""

    def test_entries_follow_root_rank_within_each_group(self) -> None:
        """The invariant is per group, not global: a dictionary that lacks the
        top-ranked root legitimately opens on the next one it does have."""
        if not self.camel.available:
            self.skipTest("CAMeL not installed")
        for q in ("بكى", "مشى", "دعا", "رمى", "بيوت", "خاف"):
            with self.subTest(q):
                r = self.find(q)
                rank = {c.root: i for i, c in enumerate(r.roots)}
                for g in r.groups:
                    seq = [rank.get(e.root, len(rank)) for e in g.entries]
                    self.assertEqual(seq, sorted(seq), f"{q}/{g.slug} out of rank order")

    def test_best_available_root_leads_each_group(self) -> None:
        if not self.camel.available:
            self.skipTest("CAMeL not installed")
        for q in ("بكى", "مشى", "دعا", "رمى"):
            with self.subTest(q):
                r = self.find(q)
                rank = {c.root: i for i, c in enumerate(r.roots)}
                for g in r.groups:
                    present = {e.root for e in g.entries}
                    best = min(present, key=lambda x: rank.get(x, len(rank)))
                    self.assertEqual(g.entries[0].root, best)


if __name__ == "__main__":
    unittest.main()


class TestCrossDictionaryReach(Base):
    """Roots must not be unreachable because two editions spell them differently."""

    def test_defective_roots_reach_both_dictionaries(self) -> None:
        """al-Sihah writes بكى (-> بكي); Lisan writes بكا. Same root, and before the
        weak-final expansion a search found one book and silently missed the other."""
        for q in ("بكى", "بغى", "ثوى", "رمى"):
            with self.subTest(q):
                slugs = {g.slug for g in self.find(q).groups}
                self.assertEqual(slugs, {"al-sihah", "lisan-al-arab"}, f"{q} -> {slugs}")

    def test_exact_root_is_never_displaced_by_a_variant(self) -> None:
        """ق.ر.ا and ق.ر.ي are different roots, so a variant is offered BELOW the exact
        match, never in place of it."""
        from lughat.search import weak_final_variants

        self.assertEqual(sorted(weak_final_variants("بكي")), ["بكا", "بكو"])
        self.assertEqual(weak_final_variants("كتب"), [])
        r = self.find("جذر:كتب")
        self.assertTrue(r.groups)
        for g in r.groups:
            self.assertEqual(g.entries[0].root, "كتب")

    def test_sihah_roots_are_mostly_reachable_in_lisan(self) -> None:
        """Lisan incorporates al-Sihah, so a large gap means we are losing entries."""
        import sqlite3 as _sq

        from lughat.search import weak_final_variants

        conn = _sq.connect(f"file:{DB}?mode=ro", uri=True)
        sr = {r[0] for r in conn.execute(
            "SELECT DISTINCT e.root FROM entries e JOIN dictionaries d ON d.id=e.dict_id"
            " WHERE d.slug='al-sihah'")}
        lr = {r[0] for r in conn.execute(
            "SELECT DISTINCT e.root FROM entries e JOIN dictionaries d ON d.id=e.dict_id"
            " WHERE d.slug='lisan-al-arab'")}
        conn.close()
        unreachable = {
            r for r in sr - lr if not (set(weak_final_variants(r)) & lr)
        }
        # Was 185 before the باب-synthesis fix and the weak-final expansion.
        self.assertLess(len(unreachable) / len(sr), 0.02, f"{len(unreachable)} unreachable")
