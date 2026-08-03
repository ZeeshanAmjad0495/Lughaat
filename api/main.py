"""Lughat search API.

    .venv/bin/uvicorn api.main:app --reload

Read-only over the corpus built by `python3 -m ingest.build`. Both clients — the React
PWA and the Expo app — talk to this; neither ever holds a provider key or the CAMeL
database.
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi import Path as FPath
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from lughat.analyzer.camel import CamelAnalyzer
from lughat.analyzer.corpus import CorpusAnalyzer
from lughat.search import get_entry, list_dictionaries, search
from lughat.translate import (
    SYSTEM_PROMPTS,
    Completion,
    DeepSeekTranslator,
    TranslationError,
    join_stream,
    load_config,
)

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = Path(os.environ.get("LUGHAT_DB", ROOT / "lughat.sqlite"))

state: dict = {}


#: Upper bound on `q`. FTS5 turns the query into one phrase, so a long repeated-token
#: string makes it intersect that many position lists across every matching row: 1,000
#: repetitions of `من` cost 1.55 s of single-CPU time and returned nothing, stalling
#: every other request. Pasting a quoted line of Lisan is a normal user action, not
#: only an attack.
MAX_QUERY_CHARS = 300

REQUIRED_TABLES = ("dictionaries", "entries", "entries_fts", "page_index")


def _connect(path: Path) -> sqlite3.Connection:
    if not path.exists():
        raise RuntimeError(f"{path} not found — run: python3 -m ingest.build")
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def _check_schema(conn: sqlite3.Connection, path: Path) -> None:
    """Fail at startup, not on every request.

    `path.exists()` alone let LUGHAT_DB point at any file: a text file or a foreign
    SQLite database booted cleanly and then returned 500 from every endpoint forever,
    because the analyzers load lazily and startup never touched a table.
    """
    try:
        present = {
            r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table','view')"
            )
        }
    except sqlite3.DatabaseError as exc:
        raise RuntimeError(f"{path} is not a SQLite database: {exc}") from exc
    missing = [t for t in REQUIRED_TABLES if t not in present]
    if missing:
        raise RuntimeError(
            f"{path} is not a Lughat corpus (missing {', '.join(missing)}) — "
            "run: python3 -m ingest.build"
        )


def _connect_rw(path: Path) -> sqlite3.Connection:
    """A second, writable connection — used only for `translations`.

    The corpus connection stays read-only so no request path can mutate parsed
    entries. Translations are the one thing the API writes, so they get their own
    connection rather than downgrading that guarantee. WAL mode (set at build time)
    allows this reader/writer pair to coexist.
    """
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    _migrate_translations(conn)
    return conn


def _migrate_translations(conn: sqlite3.Connection) -> None:
    """Add `translations.complete` to a corpus built before it existed.

    Rows already present are marked complete: they were written by a client that could
    not tell a truncated translation from a finished one, so the flag is a promise
    about future writes, not a retroactive claim about old ones. `--recheck` in the
    backfill tool is how a suspect row gets re-examined.
    """
    cols = {r[1] for r in conn.execute("PRAGMA table_info(translations)")}
    if "complete" in cols:
        return
    conn.execute(
        "ALTER TABLE translations ADD COLUMN complete INTEGER NOT NULL DEFAULT 1"
    )
    conn.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # The CALIMA database costs ~1s and ~390 MB resident. Load it once, here — never
    # per request. `available` forces the load so a broken install surfaces at startup
    # rather than on the first user query.
    camel = CamelAnalyzer()
    camel.available
    state["camel"] = camel
    # One shared connection rather than one per request. sqlite3.threadsafety == 3
    # (serialized) so this is safe across the threadpool, and it bounds memory: each
    # per-request connection kept its own page cache against a 64 KiB-page database,
    # so RSS tracked peak concurrency to 1.37 GB and never returned to the OS.
    conn = _connect(DB_PATH)
    _check_schema(conn, DB_PATH)
    state["conn"] = conn
    state["corpus"] = CorpusAnalyzer(conn)
    state["conn_rw"] = _connect_rw(DB_PATH)
    state["write_lock"] = threading.Lock()
    cfg = load_config()
    state["translator"] = DeepSeekTranslator(cfg)
    state["translator_configured"] = cfg.configured
    # Captured here so the sync `/search` handler, which runs in the threadpool, can
    # hand prefetch work back to the loop.
    state["loop"] = asyncio.get_running_loop()
    yield
    state["conn_rw"].close()
    conn.close()
    state.clear()


app = FastAPI(
    title="Lughat",
    description="Classical Arabic dictionary aggregator",
    version="0.2.0",
    lifespan=lifespan,
)

# The PWA is served from a different origin in development, and the Expo app from
# none at all. Single-user, local-first: no credentials are involved.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


def db() -> sqlite3.Connection:
    conn = state.get("conn")
    if conn is None:  # pragma: no cover - only outside the lifespan
        raise HTTPException(503, "database not ready")
    return conn


@app.get("/health")
def health(conn: sqlite3.Connection = Depends(db)) -> dict:
    n = conn.execute("SELECT count(*) FROM entries").fetchone()[0]
    return {
        "status": "ok",
        "database": str(DB_PATH),
        "entries": n,
        "analyzers": {
            "camel": state["camel"].status if "camel" in state else "not loaded",
            "corpus": state["corpus"].status if "corpus" in state else "not loaded",
        },
        "translation": {
            "configured": bool(state.get("translator_configured")),
            "model": state["translator"].model if "translator" in state else None,
            "languages": sorted(SYSTEM_PROMPTS),
            "cached": conn.execute("SELECT count(*) FROM translations").fetchone()[0],
        },
    }


@app.get("/dictionaries")
def dictionaries(conn: sqlite3.Connection = Depends(db)) -> list[dict]:
    return list_dictionaries(conn)


@app.get("/search")
def search_endpoint(
    q: str = Query(..., max_length=MAX_QUERY_CHARS,
                   description="Arabic query; prefix with جذر: to force a root"),
    dicts: str | None = Query(None, max_length=500,
                              description="comma-separated dictionary slugs"),
    mode: Literal["root", "headword", "fulltext"] = "root",
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=100_000),
    prefetch: Literal["en", "ur", "none"] = Query(
        "none", description="start translating the top hits into this language now"),
    conn: sqlite3.Connection = Depends(db),
) -> dict:
    slugs = [s.strip() for s in dicts.split(",") if s.strip()] if dicts else None
    if slugs:
        known = {d["slug"] for d in list_dictionaries(conn)}
        unknown = [s for s in slugs if s not in known]
        if unknown:
            raise HTTPException(400, f"unknown dictionaries: {', '.join(unknown)}")
    result = search(
        conn, state.get("camel"), state.get("corpus"),
        q, dicts=slugs, mode=mode, limit=limit, offset=offset,
    )
    payload = result.as_dict()
    if prefetch != "none":
        payload["prefetching"] = schedule_prefetch(payload, prefetch)
    return payload


@app.get("/entry/{entry_id}")
def entry(
    entry_id: int = FPath(..., ge=1, le=2**63 - 1),
    conn: sqlite3.Connection = Depends(db),
) -> dict:
    row = get_entry(conn, entry_id)
    if row is None:
        raise HTTPException(404, f"no entry {entry_id}")
    row["translations"] = {
        r["lang"]: {"text": r["text"], "model": r["model"], "created_at": r["created_at"]}
        for r in conn.execute(
            "SELECT lang, text, model, created_at FROM translations WHERE entry_id = ?",
            (entry_id,),
        )
    }
    return row


def _cached_translation(conn: sqlite3.Connection, entry_id: int, lang: str) -> sqlite3.Row | None:
    """Only a COMPLETE translation counts as cached.

    A partial row is kept so the reader can still see what was rendered, but it must
    not short-circuit generation — otherwise one interrupted run permanently pins the
    entry to a truncated translation, since a cached row is never regenerated.
    """
    return conn.execute(
        "SELECT text, model, created_at FROM translations"
        " WHERE entry_id = ? AND lang = ? AND complete = 1",
        (entry_id, lang),
    ).fetchone()


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


# ---------------------------------------------------------------- prefetch ----
#
# Translating on demand means the reader waits out the whole generation after deciding
# they want it. Starting the work when the search lands hides most of that latency.
#
# Every bound here exists because this spends money on a paid API without anyone
# pressing a button, so it must never be able to run away:
#   * only entries with no COMPLETE cached translation are queued;
#   * an (entry, lang) already being worked on is never queued twice;
#   * at most PREFETCH_PER_SEARCH entries per search, taken in the order the ranking
#     produced, so it warms what the reader is most likely to open;
#   * entries past PREFETCH_MAX_CHARS are skipped — the giant articles are exactly the
#     expensive ones and the least likely to be read end to end;
#   * PREFETCH_CONCURRENCY caps simultaneous provider calls;
#   * the whole thing is off unless LUGHAT_PREFETCH is set.

PREFETCH_PER_SEARCH = int(os.environ.get("LUGHAT_PREFETCH_PER_SEARCH", "3"))
PREFETCH_CONCURRENCY = int(os.environ.get("LUGHAT_PREFETCH_CONCURRENCY", "2"))
PREFETCH_MAX_CHARS = int(os.environ.get("LUGHAT_PREFETCH_MAX_CHARS", "12000"))
PREFETCH_ENABLED = os.environ.get("LUGHAT_PREFETCH", "").lower() in {"1", "true", "yes"}


def _prefetch_state() -> tuple[set, asyncio.Semaphore, set]:
    if "prefetch_inflight" not in state:
        state["prefetch_inflight"] = set()
        state["prefetch_sem"] = asyncio.Semaphore(PREFETCH_CONCURRENCY)
        # Strong references: asyncio only holds a weak one, so a task nobody keeps can
        # be garbage-collected mid-flight and the translation silently never happens.
        state["prefetch_tasks"] = set()
    return state["prefetch_inflight"], state["prefetch_sem"], state["prefetch_tasks"]


async def _prefetch_one(entry_id: int, lang: str) -> None:
    inflight, sem, _ = _prefetch_state()
    key = (entry_id, lang)
    try:
        async with sem:
            conn: sqlite3.Connection = state["conn"]
            # Re-checked inside the semaphore: the reader may have translated this
            # themselves while the task sat in the queue.
            if _cached_translation(conn, entry_id, lang) is not None:
                return
            row = get_entry(conn, entry_id)
            if row is None:
                return
            translator: DeepSeekTranslator = state["translator"]
            pieces: list[str] = []
            complete = False
            async for event in translator.stream(row["body"], lang):
                if isinstance(event, Completion):
                    complete = event.complete
                    continue
                pieces.append(event.text)
            text = join_stream(pieces)
            if not text:
                return
            with state["write_lock"]:
                state["conn_rw"].execute(
                    """INSERT OR REPLACE INTO translations
                           (entry_id, lang, model, text, complete)
                       VALUES (?, ?, ?, ?, ?)""",
                    (entry_id, lang, translator.model, text, int(complete)),
                )
                state["conn_rw"].commit()
    except (TranslationError, sqlite3.Error, asyncio.CancelledError):
        # A speculative translation that fails costs the reader nothing: the on-demand
        # path will try again and report properly. Never surface it as a request error.
        pass
    finally:
        inflight.discard(key)


def schedule_prefetch(result: dict, lang: str) -> int:
    """Queue background translations for the top hits of a search. Returns how many."""
    if not PREFETCH_ENABLED or not state.get("translator_configured"):
        return 0
    if lang not in SYSTEM_PROMPTS:
        return 0
    # `/search` is a sync endpoint — FastAPI runs it in the threadpool because the
    # CAMeL analysis is CPU-bound and would otherwise stall the event loop — so there
    # is no running loop here to create a task on. The loop captured at startup is.
    loop: asyncio.AbstractEventLoop | None = state.get("loop")
    if loop is None:
        return 0
    inflight, _, tasks = _prefetch_state()
    conn: sqlite3.Connection = state["conn"]

    queued = 0
    for group in result.get("groups", []):
        for entry in group.get("entries", []):
            if queued >= PREFETCH_PER_SEARCH:
                return queued
            entry_id = entry.get("id")
            if entry_id is None or entry.get("body_chars", 0) > PREFETCH_MAX_CHARS:
                continue
            key = (entry_id, lang)
            if key in inflight or _cached_translation(conn, entry_id, lang) is not None:
                continue
            inflight.add(key)
            fut = asyncio.run_coroutine_threadsafe(_prefetch_one(entry_id, lang), loop)
            tasks.add(fut)
            fut.add_done_callback(tasks.discard)
            queued += 1
    return queued


@app.post("/entry/{entry_id}/translate")
async def translate_entry(
    entry_id: int = FPath(..., ge=1, le=2**63 - 1),
    lang: Literal["en", "ur"] = Query("en"),
    conn: sqlite3.Connection = Depends(db),
) -> StreamingResponse:
    """Translate one entry, streaming the result as it generates.

    Server-sent events rather than a plain chunked body: the client needs to tell a
    cache hit from a fresh generation, and needs a terminal event it can distinguish
    from a truncated connection.

    Never calls the provider twice for the same (entry, language) — a cached row is
    returned whole and immediately. The corpus is immutable, so a translation cannot
    go stale.
    """
    row = get_entry(conn, entry_id)
    if row is None:
        raise HTTPException(404, f"no entry {entry_id}")

    cached = _cached_translation(conn, entry_id, lang)
    translator: DeepSeekTranslator = state["translator"]
    body: str = row["body"]

    async def events():
        if cached is not None:
            yield _sse({
                "type": "cached", "lang": lang, "text": cached["text"],
                "model": cached["model"], "created_at": cached["created_at"],
            })
            yield _sse({"type": "done", "cached": True, "complete": True,
                        "chars": len(cached["text"])})
            return

        pieces: list[str] = []
        complete, detail = False, "the stream ended before the provider finished"
        try:
            yield _sse({"type": "start", "lang": lang, "model": translator.model,
                        "source_chars": len(body)})
            async for event in translator.stream(body, lang):
                if isinstance(event, Completion):
                    complete, detail = event.complete, event.detail
                    continue
                pieces.append(event.text)
                yield _sse({"type": "delta", "text": event.text})
        except TranslationError as exc:
            # Deliberately not cached: a failed generation must not poison the entry.
            yield _sse({"type": "error", "message": str(exc)})
            return

        text = join_stream(pieces)
        if not text:
            yield _sse({"type": "error", "message": "the provider returned nothing"})
            return
        if not complete:
            # Kept, not discarded — partial prose is still worth reading — but stored
            # and reported as partial so it is never mistaken for the whole entry and
            # can be regenerated later.
            yield _sse({"type": "warning", "message": f"partial translation: {detail}"})

        try:
            with state["write_lock"]:
                state["conn_rw"].execute(
                    """INSERT OR REPLACE INTO translations
                           (entry_id, lang, model, text, complete)
                       VALUES (?, ?, ?, ?, ?)""",
                    (entry_id, lang, translator.model, text, int(complete)),
                )
                state["conn_rw"].commit()
        except sqlite3.Error as exc:
            # The translation is still good; only persistence failed. Say so rather
            # than discarding what the reader is already looking at.
            yield _sse({"type": "warning", "message": f"could not cache: {exc}"})

        yield _sse({"type": "done", "cached": False, "chars": len(text),
                    "complete": complete, "model": translator.model})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
