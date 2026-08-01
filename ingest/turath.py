"""Download and decode turath.io book dumps.

turath serves book dumps from files.turath.io with the first 21 JSON keys obfuscated
as single Arabic combining marks (U+064B..U+065F). This module downloads a book
verbatim and provides the key expansion separately, so the on-disk raw.json stays
byte-identical to what the server sent.

Deliberately stdlib-only: Phase 0 should not need a virtualenv.

The npm `turath-sdk` package is NOT usable -- its getBookFile targets the retired
`books/{id}.json` path (404) and its response type describes a schema that no longer
exists. We speak to the endpoint directly.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FILES_BASE = "https://files.turath.io"
BOOKS_PREFIX = "books-v3"  # versioned: `books/` -> `books-v3/` has already rotated once
USER_AGENT = "lughat-ingest/0.1 (personal dictionary aggregator; one-shot corpus fetch)"

# Recovered from the app.turath.io bundle (build 7.0.97). Index = ord(key) - 0x064B.
# Independently corroborated against a structural probe of book 7030: every decoded
# name matched the observed value shape (pdf_links -> {root, files}, author_id -> 906,
# cat_id -> 30, headings -> list[12719], volume_bounds -> dict[40]).
KEY_TABLE: tuple[str, ...] = (
    "meta", "id", "name", "type", "printed", "pdf_links", "info", "info_long",
    "version", "author_id", "cat_id", "date_built", "author_page_start", "indexes",
    "volumes", "headings", "print_pg_to_pg", "volume_bounds", "page_map",
    "page_headings", "non_author",
)
assert len(KEY_TABLE) == 21

_OBFUSCATED_LO, _OBFUSCATED_HI = 0x064B, 0x065F


class TurathError(RuntimeError):
    """Raised when a download or decode fails a sanity check."""


@dataclass(frozen=True)
class Download:
    """Provenance for one fetched book, recorded in corpus/sources.md."""

    book_id: int
    url: str
    path: Path
    bytes: int
    sha256: str
    etag: str | None
    last_modified: str | None
    fetched_at: str


def _expand_key(key: str, unknown: list[str]) -> str:
    if len(key) == 1 and _OBFUSCATED_LO <= ord(key) <= _OBFUSCATED_HI:
        return KEY_TABLE[ord(key) - _OBFUSCATED_LO]
    # Other single-char Arabic keys are legitimate data (letter-keyed indexes exist in
    # some books). Collect rather than raise so ingestion stays debuggable, but surface
    # them -- an unexpected one may mean the key table has grown.
    if len(key) == 1 and 0x0600 <= ord(key) <= 0x06FF:
        unknown.append(f"U+{ord(key):04X} {key!r}")
    return key


def expand_keys(obj: Any, unknown: list[str] | None = None) -> Any:
    """Recursively rename obfuscated keys.

    Operates on the *parsed* object. The turath web app instead regexes the raw
    response text, which is unsafe here: Arabic page text contains the very same
    combining marks and would be corrupted.
    """
    sink = [] if unknown is None else unknown
    if isinstance(obj, dict):
        return {_expand_key(k, sink): expand_keys(v, sink) for k, v in obj.items()}
    if isinstance(obj, list):
        return [expand_keys(v, sink) for v in obj]
    return obj


def validate(book: dict[str, Any], book_id: int) -> None:
    """Assert the decode produced the schema we expect.

    This is the real guard against key-table drift: a reordered table still decodes
    without error but produces nonsense here.
    """
    if set(book) != {"meta", "indexes", "pages"}:
        raise TurathError(f"unexpected top-level keys: {sorted(book)}")

    meta, indexes, pages = book["meta"], book["indexes"], book["pages"]
    if not isinstance(meta, dict) or not isinstance(indexes, dict):
        raise TurathError("meta/indexes are not objects -- key table may have drifted")

    # meta scalars are inconsistently typed between books (int on 7030, str on 147927).
    if int(meta.get("id", -1)) != book_id:
        raise TurathError(f"meta.id={meta.get('id')!r} does not match requested {book_id}")
    if not str(meta.get("name", "")).strip():
        raise TurathError("meta.name is empty")
    if not isinstance(indexes.get("headings"), list):
        raise TurathError("indexes.headings missing or not a list")
    if not isinstance(pages, list) or not pages:
        raise TurathError("pages missing or empty")

    bad = [i for i, p in enumerate(pages[:64]) if set(p) != {"text", "vol", "page"}]
    if bad:
        raise TurathError(f"pages[] rows have unexpected keys at indexes {bad[:5]}")


def fetch_book(book_id: int, dest: Path, *, timeout: int = 600) -> Download:
    """Download one book dump to `dest`, verbatim (still key-obfuscated)."""
    url = f"{FILES_BASE}/{BOOKS_PREFIX}/{book_id}.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")

    req = urllib.request.Request(
        url, headers={"Accept-Encoding": "gzip", "User-Agent": USER_AGENT}
    )
    digest = hashlib.sha256()
    written = 0
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                raise TurathError(f"HTTP {resp.status} for {url}")
            etag = resp.headers.get("ETag")
            last_modified = resp.headers.get("Last-Modified")
            raw = resp.headers.get("Content-Encoding", "") == "gzip"
            stream = gzip.GzipFile(fileobj=resp) if raw else resp
            with open(tmp, "wb") as fh:
                while chunk := stream.read(1 << 20):
                    fh.write(chunk)
                    digest.update(chunk)
                    written += len(chunk)
    except urllib.error.HTTPError as exc:  # unknown id returns 404 with a 0-byte body
        tmp.unlink(missing_ok=True)
        raise TurathError(f"HTTP {exc.code} for {url}") from exc

    tmp.replace(dest)
    return Download(
        book_id=book_id,
        url=url,
        path=dest,
        bytes=written,
        sha256=digest.hexdigest(),
        etag=etag,
        last_modified=last_modified,
        fetched_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    )


def load_book(path: Path) -> tuple[dict[str, Any], list[str]]:
    """Read a downloaded raw.json and return (decoded book, unknown-key warnings)."""
    unknown: list[str] = []
    with open(path, encoding="utf-8") as fh:
        book = expand_keys(json.load(fh), unknown)
    return book, sorted(set(unknown))


if __name__ == "__main__":
    import sys

    book_id = int(sys.argv[1])
    dest = Path(sys.argv[2])
    dl = fetch_book(book_id, dest)
    book, unknown = load_book(dest)
    validate(book, book_id)
    print(json.dumps({
        "id": dl.book_id, "bytes": dl.bytes, "sha256": dl.sha256,
        "etag": dl.etag, "last_modified": dl.last_modified, "fetched_at": dl.fetched_at,
        "name": book["meta"]["name"], "pages": len(book["pages"]),
        "headings": len(book["indexes"]["headings"]), "unknown_keys": unknown,
    }, ensure_ascii=False))
