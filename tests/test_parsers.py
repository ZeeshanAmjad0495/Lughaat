"""Per-dictionary parser tests, run against checked-in page fixtures.

Fixtures are prefixes of the real books (see make_fixtures.py), so these run without
the 54 MB corpus and stay meaningful when a parser is revised.
"""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ingest.parsers import lisan, sihah  # noqa: E402
from ingest.parsers.base import radical_of_section  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"
TASHKEEL_RE = re.compile(r"[ً-ْ]")


def load(slug: str) -> dict:
    return json.loads((FIXTURES / f"{slug}.pages.json").read_text(encoding="utf-8"))


class ParserContractMixin:
    """Invariants every dictionary parser must satisfy."""

    module = None
    slug = ""

    def setUp(self) -> None:
        self.entries, self.report = self.module.parse(load(self.slug))

    def test_produces_entries(self) -> None:
        self.assertGreater(len(self.entries), 0)

    def test_roots_are_normalized(self) -> None:
        # Normalization must have folded these away; their presence means a raw root
        # leaked into the match column and lookups will silently miss.
        for e in self.entries:
            with self.subTest(e.root):
                self.assertNotRegex(e.root, r"[أإآٱةى]")
                self.assertNotIn(" ", e.root)
                self.assertTrue(e.root)

    def test_bodies_preserve_diacritics(self) -> None:
        # The whole point of storing `body` raw. If this fails, display text is being
        # normalized somewhere it should not be.
        self.assertTrue(any(TASHKEEL_RE.search(e.body) for e in self.entries))

    def test_bodies_are_non_empty(self) -> None:
        self.assertEqual(self.report.empty_bodies, 0)

    def test_no_span_markup_survives(self) -> None:
        for e in self.entries:
            with self.subTest(e.root):
                self.assertNotIn("<span", e.body)
                self.assertNotIn("</span>", e.body)

    def test_pages_are_attributed(self) -> None:
        for e in self.entries:
            with self.subTest(e.root):
                self.assertGreaterEqual(e.logical_page, 1)
                self.assertTrue(e.vol)

    def test_entries_are_in_document_order(self) -> None:
        pages = [e.logical_page for e in self.entries]
        self.assertEqual(pages, sorted(pages))


class TestSihah(ParserContractMixin, unittest.TestCase):
    module = sihah
    slug = "al-sihah"

    def test_known_entry(self) -> None:
        by_root = {e.root: e for e in self.entries}
        self.assertIn("بدا", by_root)  # [بدأ]
        e = by_root["بدا"]
        self.assertEqual(e.headword, "بدأ")
        self.assertEqual(e.vol, "1")
        self.assertEqual(e.page, 35)

    def test_breadcrumb_resolves_within_a_page(self) -> None:
        """Two entries sharing one logical page can sit in different فصل sections.

        Regression test: resolving breadcrumbs by `heading.page` instead of by the
        `id=toc-N` character offset put both of these in فصل الالف.
        """
        by_root = {e.root: e for e in self.entries}
        alef, ba = by_root["اا"], by_root["بابا"]
        self.assertEqual(alef.logical_page, ba.logical_page)
        self.assertEqual(radical_of_section(alef.breadcrumb.split(" > ")[1]), "ا")
        self.assertEqual(radical_of_section(ba.breadcrumb.split(" > ")[1]), "ب")

    def test_structural_invariant_holds(self) -> None:
        # al-Sihah's headings agree with its bracketed roots; any warning is a defect.
        self.assertEqual(self.report.structure_warnings, [])


class TestLisan(ParserContractMixin, unittest.TestCase):
    module = lisan
    slug = "lisan-al-arab"

    def test_front_matter_is_excluded(self) -> None:
        """Title-page fields match the root pattern exactly and must not become entries."""
        headwords = {e.headword for e in self.entries}
        for field in ("المؤلف", "الناشر", "الطبعة"):
            with self.subTest(field):
                self.assertNotIn(field, headwords)
        # Assert the behaviour, not a count: the candidate regex is deliberately
        # broad, so the number of rejects is an implementation detail.
        self.assertGreaterEqual(self.report.dropped_front_matter, 3)
        self.assertTrue(all(e.logical_page >= 23 for e in self.entries))

    def test_body_starts_at_first_letter_section(self) -> None:
        self.assertEqual(lisan._body_start_page(load(self.slug)), 23)

    def test_known_entry(self) -> None:
        by_root = {e.root: e for e in self.entries}
        self.assertIn("اجا", by_root)  # أجأ
        e = by_root["اجا"]
        self.assertEqual(e.headword, "أجأ")
        self.assertEqual(e.vol, "1")
        self.assertEqual(e.page, 23)
        self.assertIn("أَجَأ", e.body)

    def test_unvocalized_detection_does_not_match_prose(self) -> None:
        """The detector keys on absence of harakat; a vocalized token must never match."""
        self.assertIsNone(lisan.ROOT_RE.match("كَتَبَ: قال"))
        self.assertIsNotNone(lisan.ROOT_RE.match("كتب: قال"))


if __name__ == "__main__":
    unittest.main()
