"""Root analysis: surface form -> candidate roots.

Two implementations behind one protocol:

* `CamelAnalyzer` — CAMeL Tools' CALIMA morphological analyzer. Accurate, but it is
  **GPL-2** and needs a 390 MB resident database, so it is server-only. It can never
  ship inside the Expo app.
* `CorpusAnalyzer` — lookup against the roots we extracted ourselves, plus light affix
  stripping. Weaker, but carries no licence encumbrance and is the design that ports
  to the phone for offline search.

They compose: CAMeL proposes, the corpus confirms. A root CAMeL invents that no
dictionary actually contains is worth less than one that is attested, so corpus
presence is a ranking signal rather than a filter — the reader may still want to know
the analyzer's opinion.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True, order=True)
class RootCandidate:
    """One proposed root. `score` is descending-sorted by the search pipeline."""

    score: float
    root: str  # normalized and despaced: our storage format
    source: str  # 'camel' | 'corpus' | 'literal' | 'stripped'
    masked: bool = False  # derived from a CALIMA analysis containing '#'
    attested: bool = False  # present in at least one dictionary in the corpus

    def as_dict(self) -> dict:
        return {
            "root": self.root,
            "score": round(self.score, 3),
            "source": self.source,
            "masked": self.masked,
            "attested": self.attested,
        }


@runtime_checkable
class RootAnalyzer(Protocol):
    def roots(self, word: str) -> list[RootCandidate]:
        """Candidate roots for a surface form, best first."""
        ...


def merge(*groups: list[RootCandidate]) -> list[RootCandidate]:
    """Combine candidate lists, keeping the best score per root.

    `source` is the UNION of every source that proposed the root, not the source of
    whichever candidate happened to score highest. Keeping only the winner's label
    silently rewrote CAMeL proposals as `stripped` whenever the corpus analyzer scored
    the same root higher — and a downstream filter that drops `stripped` candidates
    then deleted them outright. `يقرأ` lost قرا that way and returned قرر ("to be
    cold") instead.
    """
    best: dict[str, RootCandidate] = {}
    sources: dict[str, set[str]] = {}
    for group in groups:
        for c in group:
            if not c.root:
                continue
            sources.setdefault(c.root, set()).add(c.source)
            prev = best.get(c.root)
            if prev is None or c.score > prev.score:
                best[c.root] = c
    out = [
        RootCandidate(
            score=c.score, root=root, source="+".join(sorted(sources[root])),
            masked=c.masked, attested=c.attested,
        )
        for root, c in best.items()
    ]
    return sorted(out, key=lambda c: (-c.score, c.root))
