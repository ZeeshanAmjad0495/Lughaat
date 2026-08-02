"""Regression tests for defects found by the Phase 1 audit.

Every test here corresponds to a specific defect that shipped. They are kept together
so the failures that actually happened stay visible, rather than being diluted across
the contract tests.
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ingest.parsers import lisan, sihah  # noqa: E402
from ingest.parsers.base import (  # noqa: E402
    Breadcrumbs, PageStream, radical_of_section, split_entries,
)
from lughat.normalize import normalize, normalize_root  # noqa: E402


def book(pages: list[str], headings: list[dict] | None = None) -> dict:
    return {
        "meta": {"id": 0, "name": "test"},
        "indexes": {"headings": headings or []},
        "pages": [{"text": t, "vol": "1", "page": i} for i, t in enumerate(pages, start=1)],
    }


class TestFootnoteSeparation(unittest.TestCase):
    """Editorial apparatus must not land in entry bodies or the search index."""

    def test_footnotes_are_split_out_of_the_stream(self) -> None:
        s = PageStream(book(["[كتب] الكتاب معروف.\n_________\n(١) حاشية المحقق."]))
        self.assertNotIn("حاشية المحقق", s.text)
        self.assertIn("الكتاب معروف", s.text)
        self.assertEqual(s.notes[1], "(١) حاشية المحقق.")

    def test_body_excludes_the_apparatus(self) -> None:
        entries, _ = sihah.parse(book(["[كتب] الكتاب معروف.\n_________\n(١) قال الزمخشري."]))
        self.assertEqual(len(entries), 1)
        self.assertNotIn("الزمخشري", entries[0].body)

    def test_page_with_no_rule_is_untouched(self) -> None:
        s = PageStream(book(["نص بلا حواشي"]))
        self.assertEqual(s.text, "نص بلا حواشي")
        self.assertEqual(s.notes, {})


class TestRadicalOfSection(unittest.TestCase):
    """Returned None for most of the alphabet, silently disabling the structural check."""

    def test_bare_single_letter_headings(self) -> None:
        # All 29 of Lisan's level-1 headings are bare letters.
        for letter in ("د", "ر", "ب", "ع"):
            with self.subTest(letter):
                self.assertEqual(radical_of_section(letter), letter)

    def test_named_letters_with_final_hamza(self) -> None:
        # The names end in hamza: الباء, not البا.
        self.assertEqual(radical_of_section("فصل الباء"), "ب")
        self.assertEqual(radical_of_section("فصل التاء"), "ت")
        self.assertEqual(radical_of_section("فصل الياء"), "ي")

    def test_trailing_punctuation_does_not_defeat_lookup(self) -> None:
        self.assertEqual(radical_of_section("باب الباء:"), "ب")
        self.assertEqual(radical_of_section("باب الالف المهموزة:"), "ا")

    def test_qualified_letter_names(self) -> None:
        self.assertEqual(radical_of_section("فصل الثاء المثلثة"), "ث")
        self.assertEqual(radical_of_section("فصل الحاء المهملة"), "ح")

    def test_combined_section(self) -> None:
        self.assertEqual(radical_of_section("و- ي"), "و")

    def test_unresolvable_returns_none(self) -> None:
        self.assertIsNone(radical_of_section(""))
        self.assertIsNone(radical_of_section(None))


class TestLisanDetection(unittest.TestCase):
    """The unvocalized-only detector missed 443 roots and one whole chapter."""

    HEADINGS = [{"title": "ب", "level": 1, "page": 1}, {"title": "فصل الجيم", "level": 2, "page": 1}]

    def test_vocalized_headword_is_recovered(self) -> None:
        pages = ["<span data-type=\"title\" id=toc-1>ب</span>"
                 "<span data-type=\"title\" id=toc-2>فصل الجيم</span>\n"
                 "جلب: الجَلْبُ معروف.\nجَعَلَ: الجَعْلُ مصدر.\n"]
        entries, report = lisan.parse(book(pages, self.HEADINGS))
        self.assertIn("جعل", {e.root for e in entries})
        self.assertGreaterEqual(report.recovered_vocalized, 1)

    def test_vocalized_prose_is_not_admitted(self) -> None:
        """A vocalized token that does not fit its فصل must be rejected."""
        pages = ["<span data-type=\"title\" id=toc-1>ب</span>"
                 "<span data-type=\"title\" id=toc-2>فصل الجيم</span>\n"
                 "جلب: الجَلْبُ معروف.\nوَقَالَ: كلام مستأنف هنا.\n"]
        entries, _ = lisan.parse(book(pages, self.HEADINGS))
        self.assertNotIn("وقال", {e.root for e in entries})

    def test_colon_on_the_following_line(self) -> None:
        """The final chapter is typeset this way; requiring a same-line colon
        collapsed all 35 of its entries into a single 232,644-character row."""
        pages = ["<span data-type=\"title\" id=toc-1>ب</span>"
                 "<span data-type=\"title\" id=toc-2>فصل الجيم</span>\n"
                 "جلب: الجَلْبُ معروف.\nجرب\n: الجَرَبُ داء.\n"]
        entries, _ = lisan.parse(book(pages, self.HEADINGS))
        self.assertIn("جرب", {e.root for e in entries})

    def test_stopword_that_fits_its_section_is_kept(self) -> None:
        """عدد، وقد، قيل، قلت are genuine roots the spelling-based list swallowed."""
        headings = [{"title": "د", "level": 1, "page": 1},
                    {"title": "فصل العين المهملة", "level": 2, "page": 1}]
        pages = ["<span data-type=\"title\" id=toc-1>د</span>"
                 "<span data-type=\"title\" id=toc-2>فصل العين المهملة</span>\n"
                 "عدد: العَدُّ إِحْصاءُ الشيءِ.\n"]
        entries, _ = lisan.parse(book(pages, headings))
        self.assertIn("عدد", {e.root for e in entries})

    def test_body_start_refuses_to_guess(self) -> None:
        """Returning 0 made page_start index _starts[-1] — the LAST page — silently
        discarding the entire book."""
        with self.assertRaises(ValueError):
            lisan._body_start_page(book(["x"], [{"title": "مقدمة", "level": 1, "page": 1}]))

    def test_non_positive_heading_page_is_ignored(self) -> None:
        headings = [{"title": "أ", "level": 1, "page": 0}, {"title": "أ", "level": 1, "page": 3}]
        self.assertEqual(lisan._body_start_page(book(["a", "b", "c", "d"], headings)), 3)


class TestSihahBrackets(unittest.TestCase):
    """18 real headwords were missed by requiring `]` immediately after the root."""

    def test_bracket_with_footnote_marker(self) -> None:
        entries, _ = sihah.parse(book(["[بربخ (١)] البَرابِخُ: خَزَفُ الكُنُفِ."]))
        self.assertEqual([e.root for e in entries], ["بربخ"])

    def test_bracket_with_harakat(self) -> None:
        entries, _ = sihah.parse(book(["[آدَ] معنى الكلمة."]))
        self.assertEqual([e.root for e in entries], ["اد"])

    def test_bracket_with_spaced_radicals(self) -> None:
        entries, _ = sihah.parse(book(["[ط س] معنى الكلمة."]))
        self.assertEqual([e.root for e in entries], ["طس"])

    def test_oversized_bracket_is_not_a_headword(self) -> None:
        entries, _ = sihah.parse(book(["[هذا نص طويل جدا ليس جذرا] نص."]))
        self.assertEqual(entries, [])


class TestSplitEntries(unittest.TestCase):
    def test_empty_bodies_are_skipped(self) -> None:
        """A headword immediately followed by another carries no article."""
        entries, report = sihah.parse(book(["[كتب]\n[ضرب] معنى الضرب."]))
        self.assertEqual([e.root for e in entries], ["ضرب"])
        self.assertEqual(report.empty_bodies, 0)

    def test_last_entry_takes_the_remainder(self) -> None:
        entries, _ = sihah.parse(book(["[كتب] أول.\n[ضرب] آخر النص هنا."]))
        self.assertEqual(entries[-1].body, "آخر النص هنا.")


class TestBreadcrumbs(unittest.TestCase):
    def test_entry_titles_are_not_used_as_sections(self) -> None:
        """Level-2 nodes like '[إذا]' are headwords, not sections; using them pointed
        21 al-Sihah entries at a different root's headword."""
        headings = [{"title": "باب الالف اللينة", "level": 1, "page": 1},
                    {"title": "[إذا]", "level": 2, "page": 1}]
        pages = ["<span data-type=\"title\" id=toc-1>باب الالف اللينة</span>"
                 "<span data-type=\"title\" id=toc-2>[إذا]</span>\n[كتب] نص."]
        entries, _ = sihah.parse(book(pages, headings))
        self.assertNotIn("[", entries[0].breadcrumb or "")


class TestBuildIdempotency(unittest.TestCase):
    """A rebuild orphaned every prior row, doubling the corpus and every search result."""

    def test_rebuild_does_not_duplicate(self) -> None:
        from ingest import build as build_mod
        from lughat.dictionaries import DictionaryMeta

        meta = DictionaryMeta(
            slug="t", book_id=None, title_ar="ت", title_en="T",
            author="A", died_hijri=1, parser="sihah", source="test",
        )
        with tempfile.TemporaryDirectory() as td:
            raw = Path(td) / "raw.json"
            import json
            raw.write_text(json.dumps(book(["[كتب] الكتاب معروف.\n[ضرب] ضربه ضربا."])),
                           encoding="utf-8")
            db = Path(td) / "t.sqlite"
            conn = build_mod.connect(db)
            for _ in range(3):
                build_mod.build_one(conn, meta, raw)
            counts = {
                "dicts": conn.execute("SELECT count(*) FROM dictionaries").fetchone()[0],
                "entries": conn.execute("SELECT count(*) FROM entries").fetchone()[0],
                "fts": conn.execute("SELECT count(*) FROM entries_fts").fetchone()[0],
                "orphans": conn.execute(
                    "SELECT count(*) FROM entries WHERE dict_id NOT IN "
                    "(SELECT id FROM dictionaries)"
                ).fetchone()[0],
            }
            conn.close()
        self.assertEqual(counts, {"dicts": 1, "entries": 2, "fts": 2, "orphans": 0})


class TestNormalizeGaps(unittest.TestCase):
    def test_presentation_forms_through_fdff(self) -> None:
        """U+FDFF survived into the index 1,639 times in Lisan alone."""
        self.assertEqual(normalize("قال ﷿ ثم"), "قال ثم")
        self.assertEqual(normalize("ذكر ﷾ هنا"), "ذكر هنا")

    def test_idempotent_on_recomposing_sequences(self) -> None:
        for s in ["aٓ́", "ؤً", "كَتَبَ"]:
            with self.subTest(repr(s)):
                once = normalize(s)
                self.assertEqual(normalize(once), once)

    def test_root_normalization_is_idempotent(self) -> None:
        for s in ["ع س ك ر", "بدأ", "رمى"]:
            once = normalize_root(s)
            self.assertEqual(normalize_root(once), once)


if __name__ == "__main__":
    unittest.main()


class TestCorpusQuality(unittest.TestCase):
    """Defects found by auditing the built corpus, not the code."""

    @classmethod
    def setUpClass(cls) -> None:
        from ingest.turath import load_book

        cls.lisan_raw = ROOT / "corpus" / "lisan-al-arab" / "raw.json"
        cls.sihah_raw = ROOT / "corpus" / "al-sihah" / "raw.json"
        if not cls.lisan_raw.exists():
            raise unittest.SkipTest("corpus not downloaded")
        cls.lisan, _ = load_book(cls.lisan_raw)
        cls.sihah, _ = load_book(cls.sihah_raw)

    def test_no_root_heads_an_implausible_number_of_entries(self) -> None:
        """قال once held 99 entries — each one cut out of the article it sat inside."""
        import collections

        entries, report = lisan.parse(self.lisan)
        counts = collections.Counter(e.root for e in entries)
        worst = counts.most_common(1)[0]
        self.assertLessEqual(worst[1], lisan.MAX_ENTRIES_PER_ROOT, f"{worst[0]} x{worst[1]}")
        self.assertGreater(report.dropped_frequency, 200)

    def test_discourse_markers_are_not_roots(self) -> None:
        entries, _ = lisan.parse(self.lisan)
        roots = {e.root for e in entries}
        # Narrative markers and transmitter names that held 14-31 entries each.
        for junk in ("ويقال", "وقال", "قيل", "الجوهري", "التهذيب", "عائشه",
                     "ويروي", "الازهري", "قوله", "اراد"):
            with self.subTest(junk):
                self.assertNotIn(junk, roots)

        # Asserted as an aggregate rather than a hand-listed blacklist, because that is
        # what the filter actually guarantees: no token — genuine root or discourse
        # marker — may head more than a handful of entries. Several survivors here are
        # REAL roots (عمر، علي، سعد), which is exactly why a spelling list was the
        # wrong tool.
        import collections

        counts = collections.Counter(e.root for e in entries)
        for token in ("قال", "وقيل", "علي", "انس"):
            with self.subTest(token):
                self.assertLessEqual(counts.get(token, 0), 3)

    def test_genuine_roots_survive_the_frequency_filter(self) -> None:
        """The filter must cut junk without taking real articles with it."""
        entries, _ = lisan.parse(self.lisan)
        by_root = {}
        for e in entries:
            by_root.setdefault(e.root, []).append(e)
        # عمر held 30 fragments; the survivor must be the real 28k-character article.
        self.assertIn("عمر", by_root)
        self.assertGreater(max(len(e.body) for e in by_root["عمر"]), 20_000)
        for root in ("سعد", "قال"):
            self.assertIn(root, by_root)

    def test_missing_bab_sections_are_synthesised(self) -> None:
        """Book 1687's index jumps ت -> ج -> خ, so ث and ح roots had no section."""
        from ingest.parsers.base import radical_of_section

        entries, report = lisan.parse(self.lisan)
        self.assertEqual(sorted(report.synthesised_sections), ["ث", "ح"])
        for letter in ("ث", "ح"):
            with self.subTest(letter):
                rooted = [e for e in entries if e.root.endswith(letter)]
                correct = sum(
                    1 for e in rooted
                    if radical_of_section((e.breadcrumb or "").split(" > ")[0]) == letter
                )
                self.assertGreater(correct / max(len(rooted), 1), 0.9)

    def test_hamza_forms_file_under_one_bab(self) -> None:
        """باب الهمزة holds ء, ؤ and ئ alongside ا; comparing raw letters made 1,231
        correctly-filed entries look misfiled."""
        self.assertTrue(lisan._ends_with("الغرقئ", "ا"))
        self.assertTrue(lisan._starts_with("ابا", "ا"))
        self.assertFalse(lisan._ends_with("كتب", "ا"))

    def test_corrupt_sihah_roots_are_corrected(self) -> None:
        """The bracket says one word, the article defines another — all dot confusions."""
        entries, report = sihah.parse(self.sihah)
        roots = {e.root for e in entries}
        for fixed in ("يرق", "جيل", "خطف", "جور", "دلهم", "يسم", "حلقن"):
            with self.subTest(fixed):
                self.assertIn(fixed, roots)
        self.assertEqual(len(report.repaired_roots), len(sihah.ROOT_OVERRIDES) + 1)

    def test_correcting_roots_does_not_clobber_correct_ones(self) -> None:
        """Automatic detectors rewrote كتب -> كتت and بعث -> بغث. The override table
        is hand-verified precisely so that cannot happen."""
        entries, _ = sihah.parse(self.sihah)
        roots = {e.root for e in entries}
        for intact in ("كتب", "بعث", "حدث", "ربب", "دبب", "لحق", "ثني", "جزر"):
            with self.subTest(intact):
                self.assertIn(intact, roots)

    def test_printed_headword_survives_a_root_correction(self) -> None:
        """`headword` records the bracket as printed, so a repair stays visible."""
        entries, _ = sihah.parse(self.sihah)
        repaired = [e for e in entries if e.root == "يرق"]
        self.assertTrue(repaired)
        self.assertEqual(repaired[0].headword, "برق")
