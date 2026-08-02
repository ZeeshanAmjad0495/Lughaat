"""Measure root-resolution accuracy on held-out inflected forms.

    .venv/bin/python -m bench.root_recall [--limit N]

Why this exists: the previous "benchmark" fed each entry's own headword back to the
analyzer. `normalize_root(headword) == root` holds for all 15,298 entries, so it scored
100% while testing nothing at all. A benchmark that cannot fail is not a benchmark.

Two gold sets, deliberately separate because they measure different things:

* **curated** — hand-written (surface form -> root) pairs covering the morphological
  classes that actually break: hollow, defective, assimilated, geminate, hamzated,
  quadriliteral, reduplicated, and heavily-cliticised forms. Small, but it is ground
  truth rather than agreement with another tool.
* **held-out** — real word forms sampled from entry BODIES, never from headwords, with
  CAMeL/CALIMA as the reference. This measures *agreement with a reference analyzer*,
  not truth, and is reported as such.

Both analyzers are measured side by side: CAMeL is server-only, so the corpus analyzer's
standalone number is what the fallback path is actually worth.
"""

from __future__ import annotations

import argparse
import collections
import random
import re
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lughat.analyzer.camel import CamelAnalyzer  # noqa: E402
from lughat.analyzer.corpus import CorpusAnalyzer  # noqa: E402
from lughat.normalize import normalize_root, strip_tashkeel  # noqa: E402
from lughat.search import search  # noqa: E402

DB = ROOT / "lughat.sqlite"

#: (surface form, expected root, class). Ground truth, written by hand.
#: The classes are the ones that fail: a benchmark of sound triliterals would flatter.
CURATED: list[tuple[str, str, str]] = [
    # sound triliteral — the easy baseline
    ("كتب", "كتب", "sound"), ("يكتب", "كتب", "sound"), ("مكتوب", "كتب", "sound"),
    ("الكاتب", "كتب", "sound"), ("ضرب", "ضرب", "sound"), ("مضروب", "ضرب", "sound"),
    ("يضربون", "ضرب", "sound"), ("علم", "علم", "sound"), ("معلوم", "علم", "sound"),
    ("العالم", "علم", "sound"), ("صبر", "صبر", "sound"), ("صابر", "صبر", "sound"),
    # hollow — the medial radical vanishes in most surface forms
    ("قال", "قول", "hollow"), ("يقول", "قول", "hollow"), ("قائل", "قول", "hollow"),
    ("مقول", "قول", "hollow"), ("باع", "بيع", "hollow"), ("بائع", "بيع", "hollow"),
    ("يبيع", "بيع", "hollow"), ("نام", "نوم", "hollow"), ("نائم", "نوم", "hollow"),
    ("خاف", "خوف", "hollow"), ("سار", "سير", "hollow"), ("كان", "كون", "hollow"),
    # defective — final radical is weak
    ("رمى", "رمي", "defective"), ("يرمي", "رمي", "defective"), ("دعا", "دعا", "defective"),   # NOT د.ع.و: this corpus has no such entry
    ("مشى", "مشي", "defective"), ("بكى", "بكي", "defective"), ("سعى", "سعي", "defective"),
    # assimilated — initial و drops
    ("وعد", "وعد", "assimilated"), ("يعد", "وعد", "assimilated"),
    ("موعد", "وعد", "assimilated"), ("وصل", "وصل", "assimilated"),
    ("صلة", "وصل", "assimilated"), ("يصل", "وصل", "assimilated"),
    # geminate — the doubled radical collapses
    ("مد", "مدد", "geminate"), ("يمد", "مدد", "geminate"), ("ممدود", "مدد", "geminate"),
    ("حل", "حلل", "geminate"), ("شق", "شقق", "geminate"), ("رد", "ردد", "geminate"),
    # hamzated
    ("قرأ", "قرا", "hamzated"), ("يقرأ", "قرا", "hamzated"), ("مقروء", "قرا", "hamzated"),
    ("سأل", "سال", "hamzated"), ("أكل", "اكل", "hamzated"), ("مأكول", "اكل", "hamzated"),
    # quadriliteral, including the reduplicated class both lexica file under a geminate
    ("ترجم", "ترجم", "quadriliteral"), ("مترجم", "ترجم", "quadriliteral"),
    ("دحرج", "دحرج", "quadriliteral"), ("زلزل", "زلل", "reduplicated"),
    ("الزلزلة", "زلل", "reduplicated"), ("وسوس", "وسس", "reduplicated"),
    # clitics stacked on the front and back
    ("وبالكتاب", "كتب", "cliticised"), ("فسيكتبونها", "كتب", "cliticised"),
    ("بمكتبتهم", "كتب", "cliticised"), ("والعلماء", "علم", "cliticised"),
    ("للكاتبين", "كتب", "cliticised"), ("كتبهم", "كتب", "cliticised"),
]

WORD = re.compile(r"[ء-ي]{3,12}")


@dataclass
class Score:
    n: int = 0
    top1: int = 0
    top3: int = 0
    present: int = 0
    empty: int = 0

    def add(self, ranked: list[str], gold: str) -> None:
        self.n += 1
        if not ranked:
            self.empty += 1
            return
        if ranked[0] == gold:
            self.top1 += 1
        if gold in ranked[:3]:
            self.top3 += 1
        if gold in ranked:
            self.present += 1

    def row(self, label: str) -> str:
        if not self.n:
            return f"  {label:16} (no cases)"
        pct = lambda k: f"{k / self.n:6.1%}"  # noqa: E731
        return (
            f"  {label:16} n={self.n:5}  top1={pct(self.top1)}  top3={pct(self.top3)}  "
            f"in-list={pct(self.present)}  empty={pct(self.empty)}"
        )


def held_out_set(conn: sqlite3.Connection, camel: CamelAnalyzer, corpus: CorpusAnalyzer,
                 limit: int, seed: int = 20260802) -> list[tuple[str, str]]:
    """Sample word forms from entry BODIES and label them with CALIMA's reading.

    Never from headwords: a headword IS its root here, which is what made the previous
    benchmark vacuous. A body word is a genuinely inflected, unseen form.
    """
    rows = conn.execute(
        "SELECT root, body FROM entries WHERE length(body) > 400 ORDER BY id"
    ).fetchall()
    rng = random.Random(seed)
    rng.shuffle(rows)

    out: list[tuple[str, str]] = []
    for root, body in rows:
        for word in WORD.findall(strip_tashkeel(body[:1200])):
            surface = normalize_root(word)
            if len(surface) < 3 or surface == root:
                continue
            cands = camel.roots(word)
            # Keep only words CALIMA reads unambiguously: exactly one unmasked root,
            # and that root attested in our corpus. Anything else is not gold.
            clean = {c.root for c in cands if not c.masked}
            if len(clean) != 1:
                continue
            gold = clean.pop()
            if not corpus.is_attested(gold):
                continue
            out.append((word, gold))
            break  # at most one sample per entry, so no root dominates
        if len(out) >= limit:
            break
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=1500)
    args = ap.parse_args()

    if not DB.exists():
        sys.exit(f"{DB} not built — run: python3 -m ingest.build")

    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    camel = CamelAnalyzer()
    corpus = CorpusAnalyzer(sqlite3.connect(f"file:{DB}?mode=ro", uri=True))

    print(f"camel: {camel.status}   corpus: {corpus.status}\n")

    # ---- curated ground truth ------------------------------------------------
    by_class_full: dict[str, Score] = collections.defaultdict(Score)
    by_class_corpus: dict[str, Score] = collections.defaultdict(Score)
    full_all, corpus_all = Score(), Score()
    misses: list[tuple[str, str, list[str]]] = []

    for surface, gold, cls in CURATED:
        ranked = [c.root for c in search(conn, camel, corpus, surface).roots]
        by_class_full[cls].add(ranked, gold)
        full_all.add(ranked, gold)
        if not ranked or ranked[0] != gold:
            misses.append((surface, gold, ranked[:3]))

        solo = [c.root for c in search(conn, None, corpus, surface).roots]
        by_class_corpus[cls].add(solo, gold)
        corpus_all.add(solo, gold)

    print("CURATED (ground truth) — full pipeline, CAMeL + corpus")
    for cls in sorted(by_class_full):
        print(by_class_full[cls].row(cls))
    print(full_all.row("ALL"))

    print("\nCURATED — corpus analyzer ALONE (the CAMeL-less fallback)")
    for cls in sorted(by_class_corpus):
        print(by_class_corpus[cls].row(cls))
    print(corpus_all.row("ALL"))

    if misses:
        print(f"\n  top-1 misses ({len(misses)}):")
        for surface, gold, got in misses:
            print(f"    {surface:14} want {gold:8} got {got}")

    # ---- held-out, CALIMA as reference ---------------------------------------
    print(f"\nHELD-OUT — {args.limit} inflected forms sampled from entry bodies")
    print("  (measures AGREEMENT WITH CALIMA, not truth)")
    sample = held_out_set(conn, camel, corpus, args.limit)
    solo_h, full_h = Score(), Score()
    for surface, gold in sample:
        full_h.add([c.root for c in search(conn, camel, corpus, surface).roots], gold)
        solo_h.add([c.root for c in search(conn, None, corpus, surface).roots], gold)
    print(full_h.row("camel+corpus"))
    print(solo_h.row("corpus only"))

    conn.close()


if __name__ == "__main__":
    main()
