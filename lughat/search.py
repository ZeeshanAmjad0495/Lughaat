"""Search pipeline: query string -> entries grouped by dictionary.

Order of operations, per the spec: normalize the input, run root analysis, and match
exact headwords in parallel; return every candidate root the analyzer proposes rather
than guessing which one the reader meant.

Results are grouped by dictionary and the groups are ordered by the author's death
year, so a reader scrolls forward through the lexical tradition rather than through an
arbitrary relevance ranking.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Any, Literal

from lughat.analyzer import RootAnalyzer, RootCandidate, merge
from lughat.normalize import normalize, normalize_root

Mode = Literal["root", "headword", "fulltext"]

#: Manual override. `جذر:كتب` ("root:ktb") looks the root up directly and skips
#: analysis entirely — the escape hatch for when the analyzer guesses wrong.
ROOT_PREFIX = "جذر:"

PREVIEW_CHARS = 320
DEFAULT_LIMIT = 50
MAX_LIMIT = 200


@dataclass
class EntryHit:
    id: int
    root: str
    headword: str
    vol: str | None
    page: int | None
    logical_page: int
    breadcrumb: str | None
    preview: str
    body_chars: int

    def as_dict(self) -> dict:
        return self.__dict__.copy()


@dataclass
class DictionaryGroup:
    slug: str
    title_ar: str
    title_en: str
    author: str
    died_hijri: int | None
    matched: int = 0          # rows matching in this dictionary, before the window
    truncated: bool = False   # more rows exist beyond what was returned
    entries: list[EntryHit] = field(default_factory=list)

    def as_dict(self) -> dict:
        d = self.__dict__.copy()
        d["entries"] = [e.as_dict() for e in self.entries]
        return d


@dataclass
class SearchResult:
    query: str
    normalized: str
    mode: Mode
    roots: list[RootCandidate]
    groups: list[DictionaryGroup]
    returned: int   # rows in this response
    matched: int    # rows matching the query in total
    limit: int
    offset: int
    analyzer: str
    explicit_root: bool = False

    @property
    def truncated(self) -> bool:
        return self.matched > self.offset + self.returned

    def as_dict(self) -> dict:
        return {
            "query": self.query,
            "normalized": self.normalized,
            "mode": self.mode,
            "explicit_root": self.explicit_root,
            "analyzer": self.analyzer,
            "roots": [r.as_dict() for r in self.roots],
            # `returned` is what is in this payload; `matched` is how many exist.
            # These were once one field named `total` that reported the former under
            # the latter's name — 10,649 matches for قال came back as "total": 400.
            "returned": self.returned,
            "matched": self.matched,
            "truncated": self.truncated,
            "limit": self.limit,
            "offset": self.offset,
            "groups": [g.as_dict() for g in self.groups],
        }


def _fts_phrase(text: str) -> str:
    """Quote user input as a single FTS5 phrase.

    Unquoted input is not just a syntax hazard — bare `-`, `*`, `NEAR`, `OR` and
    parentheses are all FTS5 operators, so a plain Arabic query containing punctuation
    raises OperationalError instead of returning nothing.
    """
    return '"' + text.replace('"', '""') + '"'


def _radicals_present(root: str, surface: str) -> bool:
    """Whether `root`'s radicals appear in order within `surface`.

    A word is built from its root by adding letters, not by removing them, so a root
    whose radicals are a subsequence of the surface is far better supported than one
    that is not. For يقرأ (normalized يقرا) this separates قرا — which is present —
    from قرر, which needs a second ر the surface does not have. CALIMA proposed both.

    Geminate roots legitimately fail this (مدد from المد), so it grants a bonus rather
    than acting as a filter.
    """
    if not root or not surface:
        return False
    it = iter(surface)
    return all(ch in it for ch in root)


def _dict_rows(conn: sqlite3.Connection, slugs: list[str] | None) -> list[sqlite3.Row]:
    sql = "SELECT id, slug, title_ar, title_en, author, died_hijri FROM dictionaries"
    params: list[Any] = []
    if slugs:
        sql += f" WHERE slug IN ({','.join('?' * len(slugs))})"
        params = list(slugs)
    # NULLs last so an undated dictionary does not lead the chronology.
    sql += " ORDER BY died_hijri IS NULL, died_hijri, slug"
    return conn.execute(sql, params).fetchall()


def _group(
    conn: sqlite3.Connection,
    dict_rows: list[sqlite3.Row],
    where: str,
    params: list[Any],
    limit: int,
    offset: int = 0,
    root_rank: list[str] | None = None,
) -> tuple[list[DictionaryGroup], int, int]:
    """Return (groups, returned, matched).

    One windowed query rather than one query per dictionary. The old loop re-ran the
    whole FTS MATCH once per dictionary — cost linear in dictionary count, 68 ms at the
    ten-dictionary target versus 17 ms for this. It also made an honest total
    impossible: `LIMIT` applied per dictionary, so `total` counted rows *returned* and
    reported 10,649 real matches for قال as 400.

    `count(*) OVER (PARTITION BY dict_id)` gives the true per-dictionary match count in
    the same pass, so truncation can be reported instead of hidden.
    """
    if not dict_rows:
        return [], 0, 0
    by_id = {d["id"]: d for d in dict_rows}
    ids = list(by_id)

    # Order by how well the root scored, then by page. Ordering by page alone put an
    # entry from a lower-ranked root first in 16 of 43 multi-root queries — `بكى`
    # opened on كيا ("to shrink from") rather than بكي.
    if root_rank:
        cases = " ".join(f"WHEN ? THEN {i}" for i in range(len(root_rank)))
        order = f"CASE e.root {cases} ELSE {len(root_rank)} END, e.logical_page"
        rank_params: list[Any] = list(root_rank)
    else:
        order, rank_params = "e.logical_page", []

    sql = f"""
        WITH m AS (
            SELECT e.id, e.dict_id, e.root, e.headword, e.vol, e.page, e.logical_page,
                   e.breadcrumb, substr(e.body, 1, ?) AS preview, length(e.body) AS n,
                   row_number() OVER (PARTITION BY e.dict_id ORDER BY {order}) AS rn,
                   count(*) OVER (PARTITION BY e.dict_id) AS matched
            FROM entries e
            WHERE e.dict_id IN ({','.join('?' * len(ids))}) AND {where}
        )
        SELECT * FROM m WHERE rn > ? AND rn <= ? ORDER BY dict_id, rn
    """
    rows = conn.execute(
        sql,
        [PREVIEW_CHARS, *rank_params, *ids, *params, offset, offset + limit],
    ).fetchall()

    buckets: dict[int, DictionaryGroup] = {}
    matched_by_dict: dict[int, int] = {}
    for r in rows:
        did = r["dict_id"]
        matched_by_dict[did] = r["matched"]
        g = buckets.get(did)
        if g is None:
            d = by_id[did]
            g = buckets[did] = DictionaryGroup(
                slug=d["slug"], title_ar=d["title_ar"], title_en=d["title_en"],
                author=d["author"], died_hijri=d["died_hijri"], matched=r["matched"],
            )
        g.entries.append(
            EntryHit(
                id=r["id"], root=r["root"], headword=r["headword"],
                vol=r["vol"], page=r["page"], logical_page=r["logical_page"],
                breadcrumb=r["breadcrumb"], preview=(r["preview"] or "").strip(),
                body_chars=r["n"],
            )
        )

    # Preserve chronological dictionary order; buckets are keyed by id.
    groups = [buckets[d["id"]] for d in dict_rows if d["id"] in buckets]
    for g in groups:
        g.truncated = g.matched > offset + len(g.entries)
    return groups, sum(len(g.entries) for g in groups), sum(matched_by_dict.values())


def search(
    conn: sqlite3.Connection,
    analyzer: RootAnalyzer | None,
    corpus_analyzer: Any | None,
    q: str,
    *,
    dicts: list[str] | None = None,
    mode: Mode = "root",
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
) -> SearchResult:
    q = (q or "").strip()
    limit = max(1, min(limit, MAX_LIMIT))
    offset = max(0, offset)
    dict_rows = _dict_rows(conn, dicts)
    status = "none"

    explicit_root = q.startswith(ROOT_PREFIX)
    if explicit_root:
        q_body = q[len(ROOT_PREFIX):].strip()
        mode = "root"
    else:
        q_body = q

    normalized = normalize(q_body)

    if not q_body:
        return SearchResult(q, normalized, mode, [], [], 0, 0, limit, offset, status, explicit_root)

    roots: list[RootCandidate] = []

    if mode == "root":
        if explicit_root:
            # Trust the reader over the analyzer.
            root = normalize_root(q_body)
            attested = bool(corpus_analyzer and corpus_analyzer.is_attested(root))
            roots = [RootCandidate(1.0, root, "literal", attested=attested)]
            status = "skipped (explicit root)"
        else:
            camel_roots = analyzer.roots(q_body) if analyzer else []
            corpus_roots = corpus_analyzer.roots(q_body) if corpus_analyzer else []
            status = getattr(analyzer, "status", "none")
            # Mark analyzer proposals that a dictionary actually contains, and demote
            # the ones nothing attests — they cannot produce results anyway.
            if corpus_analyzer:
                camel_roots = [
                    RootCandidate(
                        score=c.score if corpus_analyzer.is_attested(c.root) else c.score * 0.4,
                        root=c.root, source=c.source, masked=c.masked,
                        attested=corpus_analyzer.is_attested(c.root),
                    )
                    for c in camel_roots
                ]
            # Break ties on corpus weight before merging, so a masked CALIMA class
            # whose expansions all score identically is ordered by what the lexica
            # actually say rather than by Arabic codepoint order.
            surface = normalize_root(q_body)
            if corpus_analyzer is not None:
                camel_roots = [
                    RootCandidate(
                        score=(
                            c.score
                            + 0.15 * corpus_analyzer.corpus_weight(c.root)
                            + (0.25 if _radicals_present(c.root, surface) else 0.0)
                        ),
                        root=c.root, source=c.source, masked=c.masked, attested=c.attested,
                    )
                    for c in camel_roots
                ]

            # Which roots ONLY affix stripping proposed. Computed before the merge:
            # afterwards a root's source is the union, so a CAMeL-backed root can no
            # longer be mistaken for a stripping artefact and discarded.
            proposed_elsewhere = {c.root for c in camel_roots}
            stripped_only = {
                c.root for c in corpus_roots
                if c.source == "stripped" and c.root not in proposed_elsewhere
            }

            roots = merge(camel_roots, corpus_roots)

            # Affix stripping is a *fallback*, not a peer of real analysis. When
            # something confident already resolved the word, speculative stems are
            # noise: `كتب` is plainly the root كتب, and also yields اتب / تاب / تبا by
            # peeling letters off. Keep them only when nothing better spoke up.
            confident = any(
                r.score >= 0.9 and r.root not in stripped_only for r in roots
            )
            if confident:
                roots = [r for r in roots if r.root not in stripped_only]

        if not roots:
            return SearchResult(q, normalized, mode, [], [], 0, 0, limit, offset, status, explicit_root)

        wanted = [r.root for r in roots]
        where = f"e.root IN ({','.join('?' * len(wanted))})"
        groups, returned, matched = _group(
            conn, dict_rows, where, wanted, limit, offset, root_rank=wanted
        )

    elif mode == "headword":
        groups, returned, matched = _group(
            conn, dict_rows, "e.headword_norm = ?", [normalized], limit, offset
        )

    elif mode == "fulltext":
        where = (
            "e.id IN (SELECT rowid FROM entries_fts WHERE entries_fts MATCH ?)"
        )
        groups, returned, matched = _group(
            conn, dict_rows, where, [_fts_phrase(normalized)], limit, offset
        )

    else:
        raise ValueError(f"unknown mode {mode!r}")

    return SearchResult(
        q, normalized, mode, roots, groups, returned, matched, limit, offset,
        status, explicit_root,
    )


def get_entry(conn: sqlite3.Connection, entry_id: int) -> dict | None:
    row = conn.execute(
        """SELECT e.id, e.root, e.headword, e.body, e.vol, e.page, e.logical_page,
                  e.breadcrumb, d.slug, d.title_ar, d.title_en, d.author, d.died_hijri
           FROM entries e JOIN dictionaries d ON d.id = e.dict_id
           WHERE e.id = ?""",
        (entry_id,),
    ).fetchone()
    if row is None:
        return None
    out = dict(row)
    # The editor's apparatus for the page this entry starts on. Kept separate from the
    # body deliberately; it is a modern editor's work, not the lexicographer's.
    note = conn.execute(
        """SELECT notes FROM page_notes
           WHERE dict_id = (SELECT dict_id FROM entries WHERE id = ?)
             AND logical_page = ?""",
        (entry_id, row["logical_page"]),
    ).fetchone()
    out["page_notes"] = note[0] if note else None
    return out


def list_dictionaries(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT d.slug, d.title_ar, d.title_en, d.author, d.died_hijri, d.language,
                  d.book_id, count(e.id) AS entries
           FROM dictionaries d LEFT JOIN entries e ON e.dict_id = d.id
           GROUP BY d.id
           ORDER BY d.died_hijri IS NULL, d.died_hijri, d.slug"""
    ).fetchall()
    return [dict(r) for r in rows]
