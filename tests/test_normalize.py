"""Normalization contract tests.

These cases are the shared contract with the Expo app's TypeScript port. The fixture
is data, not code, precisely so both languages can be held to it. If you change a
rule here, the TS suite must fail until it is changed there too.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lughat.normalize import normalize, normalize_root, strip_tashkeel  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "normalize_vectors.json"


class TestGoldenVectors(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.data = json.loads(FIXTURE.read_text(encoding="utf-8"))

    def test_normalize_vectors(self) -> None:
        for case in self.data["normalize"]:
            with self.subTest(case["label"]):
                self.assertEqual(normalize(case["input"]), case["expected"])

    def test_normalize_root_vectors(self) -> None:
        for case in self.data["normalize_root"]:
            with self.subTest(case["label"]):
                self.assertEqual(normalize_root(case["input"]), case["expected"])

    def test_fixture_is_not_empty(self) -> None:
        # Guards against a truncated fixture silently making the suite vacuous.
        self.assertGreaterEqual(len(self.data["normalize"]), 15)
        self.assertGreaterEqual(len(self.data["normalize_root"]), 4)


class TestProperties(unittest.TestCase):
    def test_idempotent(self) -> None:
        for s in ["كَتَبَ", "مَكْتَبَة", "ٱلْحَمْد", "النبي ﷺ", "Lane's LEXICON"]:
            with self.subTest(s):
                self.assertEqual(normalize(normalize(s)), normalize(s))

    def test_strip_tashkeel_preserves_letter_identity(self) -> None:
        # strip_tashkeel must NOT unify letters -- that is normalize()'s job.
        self.assertEqual(strip_tashkeel("أَكْتُبُ"), "أكتب")
        self.assertEqual(strip_tashkeel("مَكْتَبَة"), "مكتبة")

    def test_hamza_variants_collapse(self) -> None:
        forms = ["أكتب", "إكتب", "آكتب", "ٱكتب", "اكتب"]
        self.assertEqual(len({normalize(f) for f in forms}), 1)

    def test_root_spacing_is_irrelevant(self) -> None:
        self.assertEqual(normalize_root("ع س ك ر"), normalize_root("عسكر"))

    def test_display_text_is_never_mutated_in_place(self) -> None:
        original = "كَتَبَ"
        normalize(original)
        self.assertEqual(original, "كَتَبَ")


if __name__ == "__main__":
    unittest.main()
