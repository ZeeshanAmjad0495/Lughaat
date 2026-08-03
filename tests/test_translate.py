"""Translation layer tests.

Nothing here contacts DeepSeek. The provider is mocked, because a test suite that
bills a real API on every run is a test suite people stop running.
"""

from __future__ import annotations

import json
import unittest.mock
import sqlite3
import sys
import unittest
from pathlib import Path
from typing import AsyncIterator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lughat.translate import (  # noqa: E402
    MAX_CONTINUATIONS,
    MAX_WORDS_PER_CHUNK,
    SYSTEM_PROMPTS,
    Completion,
    Delta,
    DeepSeekTranslator,
    ProviderConfig,
    TranslationError,
    _parse_sse_line,
    _user_prompt,
    chunk_text,
    join_stream,
    load_config,
)

DB = ROOT / "lughat.sqlite"


class TestChunking(unittest.TestCase):
    def test_short_entry_is_one_chunk(self) -> None:
        self.assertEqual(chunk_text("نص قصير"), ["نص قصير"])

    def test_empty_input(self) -> None:
        self.assertEqual(chunk_text(""), [])
        self.assertEqual(chunk_text("   \n\n  "), [])

    def test_long_entry_is_split_near_the_budget(self) -> None:
        text = "\n\n".join(["كلمة " * 500] * 8)  # 4,000 words
        chunks = chunk_text(text)
        self.assertGreater(len(chunks), 1)
        for c in chunks:
            self.assertLessEqual(len(c.split()), MAX_WORDS_PER_CHUNK)

    def test_no_text_is_lost(self) -> None:
        text = "\n\n".join(f"فقرة رقم {i} " + "كلمة " * 400 for i in range(10))
        joined = " ".join(" ".join(c.split()) for c in chunk_text(text))
        self.assertEqual(joined.split(), " ".join(text.split()).split())

    def test_an_oversized_paragraph_is_not_cut(self) -> None:
        """Splitting inside a paragraph would separate a verse from its introduction."""
        para = "كلمة " * (MAX_WORDS_PER_CHUNK + 500)
        chunks = chunk_text(para)
        self.assertEqual(len(chunks), 1)
        self.assertGreater(len(chunks[0].split()), MAX_WORDS_PER_CHUNK)


class TestPrompts(unittest.TestCase):
    def test_both_languages_present(self) -> None:
        self.assertEqual(sorted(SYSTEM_PROMPTS), ["en", "ur"])

    def test_english_prompt_states_every_spec_rule(self) -> None:
        p = SYSTEM_PROMPTS["en"]
        self.assertIn("shawāhid", p)              # keep quoted verse in Arabic
        self.assertIn("ORIGINAL ARABIC", p)
        self.assertIn("transliterated", p)         # technical terms
        self.assertIn("commentary", p.lower())      # no commentary of its own
        self.assertIn("plain prose", p.lower())
        self.assertIn("maṣdar", p)                 # a concrete example of a term

    def test_urdu_prompt_is_in_urdu(self) -> None:
        p = SYSTEM_PROMPTS["ur"]
        self.assertIn("شواہد", p)
        self.assertIn("ترجمہ", p)

    def test_continuation_chunks_are_labelled(self) -> None:
        """Without this each chunk reads as a fresh entry and gets a new heading."""
        self.assertNotIn("part", _user_prompt("x", 1, 1))
        second = _user_prompt("x", 2, 3)
        self.assertIn("part 2 of 3", second)
        self.assertIn("continuation", second)


class TestSSEParsing(unittest.TestCase):
    def test_content_delta(self) -> None:
        line = 'data: {"choices":[{"delta":{"content":"مرحبا"}}]}'
        self.assertEqual(_parse_sse_line(line), ("مرحبا", None))

    def test_terminators_and_noise_are_ignored(self) -> None:
        for line in ["data: [DONE]", "", ": keep-alive", "garbage",
                     "data: {not json}", 'data: {"choices":[]}',
                     'data: {"choices":[{"delta":{}}]}']:
            with self.subTest(line):
                self.assertEqual(_parse_sse_line(line), (None, None))

    def test_finish_reason_is_reported(self) -> None:
        """Discarding this is what let a truncated translation be cached as final."""
        self.assertEqual(
            _parse_sse_line('data: {"choices":[{"delta":{},"finish_reason":"length"}]}'),
            (None, "length"),
        )
        self.assertEqual(
            _parse_sse_line(
                'data: {"choices":[{"delta":{"content":"x"},"finish_reason":"stop"}]}'),
            ("x", "stop"),
        )

    def test_join_trims_only_the_edges(self) -> None:
        self.assertEqual(join_stream(["  a", "b", "c  "]), "abc")


class TestConfig(unittest.TestCase):
    def test_accepts_both_key_spellings(self) -> None:
        a = load_config({"DEEP_SEEK_API_KEY": "x", "DEEP_SEEK_MODEL": "m"})
        b = load_config({"DEEPSEEK_API_KEY": "x", "DEEPSEEK_MODEL": "m"})
        self.assertEqual((a.api_key, a.model), (b.api_key, b.model))

    def test_unconfigured_is_reported_not_guessed(self) -> None:
        cfg = ProviderConfig(api_key="", model="m")
        self.assertFalse(cfg.configured)

    async def _drain(self, t: DeepSeekTranslator) -> None:
        async for _ in t.stream("نص", "en"):
            pass

    def test_missing_key_raises_before_any_network_call(self) -> None:
        import asyncio

        t = DeepSeekTranslator(ProviderConfig(api_key="", model="m"))
        with self.assertRaises(TranslationError) as ctx:
            asyncio.run(self._drain(t))
        self.assertIn("DEEP_SEEK_API_KEY", str(ctx.exception))

    def test_unsupported_language_raises(self) -> None:
        import asyncio

        t = DeepSeekTranslator(ProviderConfig(api_key="k", model="m"))

        async def go():
            async for _ in t.stream("نص", "fr"):
                pass

        with self.assertRaises(TranslationError):
            asyncio.run(go())


class _FakeResponse:
    def __init__(self, lines: list[str]) -> None:
        self.status_code = 200
        self._lines = lines

    async def aiter_lines(self):
        for line in self._lines:
            yield line

    async def aread(self) -> bytes:  # pragma: no cover - only on the error path
        return b""


class _FakeClient:
    """Replays a scripted response per request and records what was sent."""

    def __init__(self, scripts: list[list[str]]) -> None:
        self.scripts = scripts
        self.payloads: list[dict] = []

    def stream(self, method, url, headers=None, json=None):  # noqa: A002, ANN001, ARG002
        self.payloads.append(json)
        script = self.scripts[min(len(self.payloads) - 1, len(self.scripts) - 1)]
        client = self

        class _Ctx:
            async def __aenter__(self):  # noqa: ANN204
                return _FakeResponse(script)

            async def __aexit__(self, *exc):  # noqa: ANN002, ANN204
                return False

        del client
        return _Ctx()

    async def __aenter__(self):  # noqa: ANN204
        return self

    async def __aexit__(self, *exc):  # noqa: ANN002, ANN204
        return False


def _sse(content: str | None = None, finish: str | None = None) -> str:
    delta = {"content": content} if content is not None else {}
    return "data: " + json.dumps({"choices": [{"delta": delta, "finish_reason": finish}]})


class TestTruncationIsDetectedAndResumed(unittest.IsolatedAsyncioTestCase):
    """The reported defect: a translation that stopped partway and was cached as final.

    `finish_reason` was discarded, so the provider running out of room mid-sentence was
    indistinguishable from it finishing. These pin the two apart.
    """

    def _translator(self, scripts, client_box):
        import httpx

        from lughat import translate as mod

        t = DeepSeekTranslator(ProviderConfig(api_key="k", model="m"))
        fake = _FakeClient(scripts)
        client_box.append(fake)
        self.enterContext(
            unittest.mock.patch.object(httpx, "AsyncClient", lambda **kw: fake)
        )
        del mod
        return t

    async def _collect(self, t):
        text, done = [], None
        async for ev in t.stream("نص عربي", "en"):
            if isinstance(ev, Completion):
                done = ev
            else:
                text.append(ev.text)
        return "".join(text), done

    async def test_natural_stop_is_complete(self) -> None:
        box: list = []
        t = self._translator([[_sse("Hello"), _sse(finish="stop")]], box)
        text, done = await self._collect(t)
        self.assertEqual(text, "Hello")
        self.assertTrue(done.complete)
        self.assertEqual(len(box[0].payloads), 1, "must not continue after `stop`")

    async def test_length_triggers_a_continuation(self) -> None:
        box: list = []
        t = self._translator(
            [[_sse("the sla"), _sse(finish="length")], [_sse("ve who"), _sse(finish="stop")]],
            box,
        )
        text, done = await self._collect(t)
        self.assertEqual(text, "the slave who", "resumed text must join seamlessly")
        self.assertTrue(done.complete)
        sent = box[0].payloads
        self.assertEqual(len(sent), 2)
        # The continuation must carry what was already written, or the model restarts.
        self.assertEqual(sent[1]["messages"][2]["role"], "assistant")
        self.assertEqual(sent[1]["messages"][2]["content"], "the sla")

    async def test_persistent_truncation_is_reported_not_hidden(self) -> None:
        box: list = []
        t = self._translator([[_sse("more"), _sse(finish="length")]], box)
        text, done = await self._collect(t)
        self.assertFalse(done.complete, "must not claim a truncated entry is finished")
        self.assertIn("incomplete", done.detail)
        self.assertTrue(text)
        self.assertEqual(len(box[0].payloads), MAX_CONTINUATIONS + 1,
                         "continuations must be bounded")

    async def test_truncated_with_no_text_does_not_loop(self) -> None:
        box: list = []
        t = self._translator([[_sse(finish="length")]], box)
        _, done = await self._collect(t)
        self.assertFalse(done.complete)
        self.assertEqual(len(box[0].payloads), 1, "no progress means stop, not retry")

    async def test_reasoning_is_disabled_and_output_is_bounded(self) -> None:
        """90% of completion tokens were reasoning, which is what caused truncation."""
        box: list = []
        t = self._translator([[_sse("x"), _sse(finish="stop")]], box)
        await self._collect(t)
        payload = box[0].payloads[0]
        self.assertEqual(payload["reasoning_effort"], "none")
        self.assertIn("max_tokens", payload)


class FakeTranslator:
    """Stands in for the provider. Counts calls so caching can be proven."""

    model = "fake-model"
    complete = True

    def __init__(self, pieces: list[str] | None = None) -> None:
        self.pieces = pieces if pieces is not None else ["Hel", "lo ", "world"]
        self.calls = 0

    async def stream(  # noqa: ARG002
        self, text: str, lang: str
    ) -> AsyncIterator[Delta | Completion]:
        self.calls += 1
        for p in self.pieces:
            yield Delta(p)
        yield Completion(complete=self.complete, detail="" if self.complete else "cut off")


class TruncatedTranslator(FakeTranslator):
    """Renders some text and then reports that it never finished."""

    complete = False


class FailingTranslator(FakeTranslator):
    async def stream(self, text, lang):  # noqa: ANN001, ARG002
        self.calls += 1
        raise TranslationError("provider exploded")
        yield ""  # pragma: no cover - makes this an async generator


@unittest.skipUnless(DB.exists(), "lughat.sqlite not built")
class TestEndpoint(unittest.TestCase):
    """Exercises the HTTP surface with the provider replaced."""

    @classmethod
    def setUpClass(cls) -> None:
        try:
            from fastapi.testclient import TestClient  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("fastapi not installed")

    def setUp(self) -> None:
        from fastapi.testclient import TestClient

        from api import main

        self.main = main
        self._ctx = TestClient(main.app)
        self.client = self._ctx.__enter__()
        # Work on a scratch entry so the real cache is left alone.
        self.entry_id = self.client.get("/search", params={"q": "جذر:ضرب"}).json()[
            "groups"
        ][0]["entries"][0]["id"]
        self._clear()

    def tearDown(self) -> None:
        self._clear()
        self._ctx.__exit__(None, None, None)

    def _clear(self) -> None:
        conn = self.main.state.get("conn_rw")
        if conn is not None:
            conn.execute("DELETE FROM translations WHERE entry_id = ?", (self.entry_id,))
            conn.commit()

    def _events(self, resp) -> list[dict]:
        return [
            json.loads(line[5:])
            for line in resp.text.splitlines()
            if line.startswith("data:")
        ]

    def test_partial_translation_is_stored_as_partial_and_regenerated(self) -> None:
        """The reported defect, end to end.

        A run that stops early used to be written under the same never-regenerated key
        as a finished one, so the entry was permanently pinned to a truncated
        translation with nothing to detect it by.
        """
        self.main.state["translator"] = TruncatedTranslator()
        events = self._events(
            self.client.post(f"/entry/{self.entry_id}/translate?lang=en")
        )
        self.assertFalse(events[-1]["complete"])
        self.assertTrue(any(e["type"] == "warning" and "partial" in e["message"]
                            for e in events), "the reader must be told it is partial")

        row = self.main.state["conn_rw"].execute(
            "SELECT text, complete FROM translations WHERE entry_id = ? AND lang='en'",
            (self.entry_id,),
        ).fetchone()
        self.assertTrue(row["text"], "partial prose is still worth keeping")
        self.assertEqual(row["complete"], 0)

        # A partial row must NOT satisfy the cache: the next attempt regenerates.
        good = FakeTranslator()
        self.main.state["translator"] = good
        events = self._events(
            self.client.post(f"/entry/{self.entry_id}/translate?lang=en")
        )
        self.assertEqual(good.calls, 1, "a partial row must not short-circuit")
        self.assertTrue(events[-1]["complete"])
        self.assertEqual(
            self.main.state["conn_rw"].execute(
                "SELECT complete FROM translations WHERE entry_id=? AND lang='en'",
                (self.entry_id,),
            ).fetchone()["complete"],
            1,
        )

    def test_streams_then_caches(self) -> None:
        fake = FakeTranslator()
        self.main.state["translator"] = fake

        r = self.client.post(f"/entry/{self.entry_id}/translate?lang=en")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/event-stream", r.headers["content-type"])
        events = self._events(r)
        self.assertEqual(events[0]["type"], "start")
        self.assertEqual("".join(e["text"] for e in events if e["type"] == "delta"),
                         "Hello world")
        self.assertEqual(events[-1], {"type": "done", "cached": False, "complete": True,
                                      "chars": 11, "model": "fake-model"})
        self.assertEqual(fake.calls, 1)

        row = self.main.state["conn_rw"].execute(
            "SELECT text, model FROM translations WHERE entry_id = ? AND lang = 'en'",
            (self.entry_id,),
        ).fetchone()
        self.assertEqual(row[0], "Hello world")
        self.assertEqual(row[1], "fake-model")

    def test_second_request_never_calls_the_provider(self) -> None:
        """The spec: never call the API twice for the same entry and language."""
        fake = FakeTranslator()
        self.main.state["translator"] = fake
        self.client.post(f"/entry/{self.entry_id}/translate?lang=en")
        self.assertEqual(fake.calls, 1)

        events = self._events(self.client.post(f"/entry/{self.entry_id}/translate?lang=en"))
        self.assertEqual(fake.calls, 1, "provider was called again for a cached entry")
        self.assertEqual(events[0]["type"], "cached")
        self.assertEqual(events[0]["text"], "Hello world")
        self.assertTrue(events[-1]["cached"])

    def test_languages_are_cached_independently(self) -> None:
        fake = FakeTranslator()
        self.main.state["translator"] = fake
        self.client.post(f"/entry/{self.entry_id}/translate?lang=en")
        self.client.post(f"/entry/{self.entry_id}/translate?lang=ur")
        self.assertEqual(fake.calls, 2)
        langs = {
            r[0] for r in self.main.state["conn_rw"].execute(
                "SELECT lang FROM translations WHERE entry_id = ?", (self.entry_id,)
            )
        }
        self.assertEqual(langs, {"en", "ur"})

    def test_a_failed_generation_is_not_cached(self) -> None:
        """Otherwise one provider hiccup poisons that entry permanently."""
        self.main.state["translator"] = FailingTranslator()
        events = self._events(self.client.post(f"/entry/{self.entry_id}/translate?lang=en"))
        self.assertEqual(events[-1]["type"], "error")
        self.assertIn("exploded", events[-1]["message"])
        cached = self.main.state["conn_rw"].execute(
            "SELECT count(*) FROM translations WHERE entry_id = ?", (self.entry_id,)
        ).fetchone()[0]
        self.assertEqual(cached, 0)

    def test_empty_generation_is_an_error_not_an_empty_cache_row(self) -> None:
        self.main.state["translator"] = FakeTranslator(pieces=["", "  "])
        events = self._events(self.client.post(f"/entry/{self.entry_id}/translate?lang=en"))
        self.assertEqual(events[-1]["type"], "error")
        self.assertEqual(
            self.main.state["conn_rw"].execute(
                "SELECT count(*) FROM translations WHERE entry_id = ?", (self.entry_id,)
            ).fetchone()[0],
            0,
        )

    def test_unknown_entry(self) -> None:
        self.assertEqual(
            self.client.post("/entry/99999999/translate?lang=en").status_code, 404
        )

    def test_unsupported_language_rejected_by_validation(self) -> None:
        self.assertEqual(
            self.client.post(f"/entry/{self.entry_id}/translate?lang=fr").status_code, 422
        )

    def test_entry_endpoint_exposes_cached_translations(self) -> None:
        self.main.state["translator"] = FakeTranslator()
        self.client.post(f"/entry/{self.entry_id}/translate?lang=en")
        body = self.client.get(f"/entry/{self.entry_id}").json()
        self.assertIn("translations", body)
        self.assertEqual(body["translations"]["en"]["text"], "Hello world")

    def test_health_reports_translation_status(self) -> None:
        block = self.client.get("/health").json()["translation"]
        self.assertIn("configured", block)
        self.assertEqual(block["languages"], ["en", "ur"])

    def test_corpus_connection_is_still_read_only(self) -> None:
        """Translations write through a separate connection; the corpus must not."""
        with self.assertRaises(sqlite3.OperationalError):
            self.main.state["conn"].execute("DELETE FROM entries WHERE id = -1")


if __name__ == "__main__":
    unittest.main()
