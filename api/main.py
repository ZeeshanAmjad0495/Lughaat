"""Lughat search API.

    .venv/bin/uvicorn api.main:app --reload

Read-only over the corpus built by `python3 -m ingest.build`. Both clients — the React
PWA and the Expo app — talk to this; neither ever holds a provider key or the CAMeL
database.
"""

from __future__ import annotations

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
    return conn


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
    return result.as_dict()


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
    return conn.execute(
        "SELECT text, model, created_at FROM translations WHERE entry_id = ? AND lang = ?",
        (entry_id, lang),
    ).fetchone()


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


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
            yield _sse({"type": "done", "cached": True, "chars": len(cached["text"])})
            return

        pieces: list[str] = []
        try:
            yield _sse({"type": "start", "lang": lang, "model": translator.model,
                        "source_chars": len(body)})
            async for piece in translator.stream(body, lang):
                pieces.append(piece)
                yield _sse({"type": "delta", "text": piece})
        except TranslationError as exc:
            # Deliberately not cached: a failed generation must not poison the entry.
            yield _sse({"type": "error", "message": str(exc)})
            return

        text = join_stream(pieces)
        if not text:
            yield _sse({"type": "error", "message": "the provider returned nothing"})
            return

        try:
            with state["write_lock"]:
                state["conn_rw"].execute(
                    """INSERT OR REPLACE INTO translations (entry_id, lang, model, text)
                       VALUES (?, ?, ?, ?)""",
                    (entry_id, lang, translator.model, text),
                )
                state["conn_rw"].commit()
        except sqlite3.Error as exc:
            # The translation is still good; only persistence failed. Say so rather
            # than discarding what the reader is already looking at.
            yield _sse({"type": "warning", "message": f"could not cache: {exc}"})

        yield _sse({"type": "done", "cached": False, "chars": len(text),
                    "model": translator.model})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
