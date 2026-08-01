"""Lughat search API.

    .venv/bin/uvicorn api.main:app --reload

Read-only over the corpus built by `python3 -m ingest.build`. Both clients — the React
PWA and the Expo app — talk to this; neither ever holds a provider key or the CAMeL
database.
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi import Path as FPath
from fastapi.middleware.cors import CORSMiddleware

from lughat.analyzer.camel import CamelAnalyzer
from lughat.analyzer.corpus import CorpusAnalyzer
from lughat.search import get_entry, list_dictionaries, search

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
    yield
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
    return row
