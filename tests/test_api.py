"""HTTP contract tests for the search API.

Skipped when FastAPI is absent so the stdlib-only ingestion suite still runs on a bare
interpreter. With the venv:  .venv/bin/python -m unittest discover -s tests
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DB = ROOT / "lughat.sqlite"

try:
    from fastapi.testclient import TestClient
    HAVE_FASTAPI = True
except ImportError:  # pragma: no cover
    HAVE_FASTAPI = False


@unittest.skipUnless(HAVE_FASTAPI, "fastapi not installed")
@unittest.skipUnless(DB.exists(), "lughat.sqlite not built")
class TestAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from api.main import app

        # Context-managed so the lifespan runs and the analyzers actually load.
        cls._ctx = TestClient(app)
        cls.client = cls._ctx.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._ctx.__exit__(None, None, None)

    def test_health(self) -> None:
        r = self.client.get("/health")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["status"], "ok")
        self.assertGreater(body["entries"], 10_000)
        self.assertIn("camel", body["analyzers"])

    def test_dictionaries(self) -> None:
        body = self.client.get("/dictionaries").json()
        self.assertEqual([d["slug"] for d in body], ["al-sihah", "lisan-al-arab"])
        years = [d["died_hijri"] for d in body]
        self.assertEqual(years, sorted(years))

    def test_search_shape(self) -> None:
        body = self.client.get("/search", params={"q": "كتب"}).json()
        for key in ("query", "normalized", "mode", "roots", "groups", "returned",
                    "matched", "truncated", "limit", "offset", "analyzer"):
            self.assertIn(key, body)
        self.assertTrue(body["groups"])
        g = body["groups"][0]
        for key in ("slug", "title_ar", "author", "died_hijri", "entries",
                    "matched", "truncated"):
            self.assertIn(key, g)
        e = g["entries"][0]
        for key in ("id", "root", "headword", "vol", "page", "preview", "body_chars"):
            self.assertIn(key, e)

    def test_search_explicit_root(self) -> None:
        body = self.client.get("/search", params={"q": "جذر:كتب"}).json()
        self.assertTrue(body["explicit_root"])
        self.assertEqual([r["root"] for r in body["roots"]], ["كتب"])

    def test_search_dictionary_filter(self) -> None:
        body = self.client.get("/search", params={"q": "كتب", "dicts": "al-sihah"}).json()
        self.assertEqual([g["slug"] for g in body["groups"]], ["al-sihah"])

    def test_search_unknown_dictionary_is_a_client_error(self) -> None:
        r = self.client.get("/search", params={"q": "كتب", "dicts": "nope"})
        self.assertEqual(r.status_code, 400)

    def test_search_bad_mode_is_a_validation_error(self) -> None:
        r = self.client.get("/search", params={"q": "كتب", "mode": "sideways"})
        self.assertEqual(r.status_code, 422)

    def test_search_limit_bounds(self) -> None:
        self.assertEqual(
            self.client.get("/search", params={"q": "كتب", "limit": 0}).status_code, 422
        )
        self.assertEqual(
            self.client.get("/search", params={"q": "كتب", "limit": 9999}).status_code, 422
        )

    def test_search_requires_q(self) -> None:
        self.assertEqual(self.client.get("/search").status_code, 422)

    def test_fulltext_mode_does_not_500_on_operators(self) -> None:
        for q in ["كتب OR ضرب", "كتب*", "(كتب", 'a"b']:
            with self.subTest(q):
                r = self.client.get("/search", params={"q": q, "mode": "fulltext"})
                self.assertEqual(r.status_code, 200)

    def test_entry_roundtrip(self) -> None:
        body = self.client.get("/search", params={"q": "كتب"}).json()
        eid = body["groups"][0]["entries"][0]["id"]
        entry = self.client.get(f"/entry/{eid}").json()
        self.assertEqual(entry["id"], eid)
        self.assertTrue(entry["body"])
        self.assertIn("page_notes", entry)
        self.assertIn("title_ar", entry)

    def test_entry_missing(self) -> None:
        self.assertEqual(self.client.get("/entry/99999999").status_code, 404)

    def test_entry_bad_id(self) -> None:
        self.assertEqual(self.client.get("/entry/abc").status_code, 422)

    def test_response_is_valid_utf8_arabic(self) -> None:
        r = self.client.get("/search", params={"q": "كتب"})
        self.assertIn("application/json", r.headers["content-type"])
        self.assertIn("كتب", r.text)


if __name__ == "__main__":
    unittest.main()
