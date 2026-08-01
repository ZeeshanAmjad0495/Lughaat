"""Root lookup derived from our own corpus.

No external morphological database, and therefore no GPL encumbrance and nothing to
download. It is weaker than CALIMA, but it is the design that ports to the phone: the
same root set ships inside the SQLite pack, and the same affix tables can be
reimplemented in TypeScript for offline search.

The strategy is deliberately conservative. It only ever proposes roots that are
*attested* in a dictionary we have parsed, so it cannot invent a root that would
return an empty result set.
"""

from __future__ import annotations

import functools
import math
import sqlite3
import threading

from lughat.normalize import normalize, normalize_root
from . import RootCandidate

#: Proclitics and prefixes, longest first so the greedy strip takes the biggest bite.
#: Conjunctions and prepositions fuse onto the word in Arabic orthography, so
#: `وبالكتاب` is one token meaning "and-with-the-book".
PREFIXES: tuple[str, ...] = (
    "وبال", "فبال", "وكال", "بال", "كال", "فال", "وال", "لل", "ال",
    "است", "يست", "تست", "نست", "مست",
    "مت", "من", "ين", "تن",
    "و", "ف", "ب", "ك", "ل", "س", "ا", "ي", "ت", "ن", "م",
)

#: Enclitics and inflectional suffixes, longest first.
SUFFIXES: tuple[str, ...] = (
    "تموها", "كموها", "ناها", "تموه", "وهما", "هما", "كما", "هم", "هن", "كم", "كن",
    "نا", "ها", "تم", "تن", "ون", "ين", "ان", "ات", "وا", "تا", "يا",
    "ه", "ك", "ي", "ا", "ت", "ن", "ة",
)

#: Letters that drop out of weak roots. `قال` surfaces for the root `قول`, `باع` for
#: `بيع`, so a hollow surface form is shorter than its root.
WEAK = ("و", "ي", "ا")

#: Letters a weak radical can *surface* as, which is a wider set than the letters it
#: can *be*. ماء is spelled with ا and ء; its root is موه. ه belongs here even though
#: it is never a CALIMA `#` expansion.
WEAK_SURFACE = ("و", "ي", "ا", "ء", "ؤ", "ئ", "ى", "ه")
WEAK_TARGETS = ("و", "ي", "ا", "ه", "ء")

MIN_ROOT, MAX_ROOT = 2, 7


def _weak_substitutions(stem: str, positions: list[int]) -> list[str]:
    """Every stem reachable by re-spelling the weak letters at `positions`."""
    import itertools

    out = []
    for repl in itertools.product(WEAK_TARGETS, repeat=len(positions)):
        chars = list(stem)
        for pos, ch in zip(positions, repl):
            chars[pos] = ch
        out.append("".join(chars))
    return out


class CorpusAnalyzer:
    """Resolve a surface form against roots actually present in the corpus."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._roots: frozenset[str] = frozenset()
        self._counts: dict[str, int] = {}
        self._weight: dict[str, int] = {}
        self._loaded = False
        # This analyzer is a process-wide singleton but FastAPI runs sync endpoints in
        # a threadpool, so its dedicated connection needs guarding.
        self._lock = threading.Lock()

    @property
    def status(self) -> str:
        return f"ready ({len(self.known_roots)} roots)" if self.known_roots else "empty"

    @property
    def known_roots(self) -> frozenset[str]:
        self._load()
        return self._roots

    def _load(self) -> None:
        if self._loaded:
            return
        with self._lock:
            if self._loaded:  # another thread won the race
                return
            rows = self._conn.execute(
                "SELECT root, count(*), sum(length(body)) FROM entries GROUP BY root"
            ).fetchall()
            self._counts = {r[0]: r[1] for r in rows if r[0]}
            self._weight = {r[0]: (r[2] or 0) for r in rows if r[0]}
            self._roots = frozenset(self._counts)
            self._loaded = True

    def is_attested(self, root: str) -> bool:
        return root in self.known_roots

    def entry_count(self, root: str) -> int:
        self._load()
        return self._counts.get(root, 0)

    def corpus_weight(self, root: str) -> float:
        """How much the corpus actually says about a root, 0..1.

        Used to break ties on evidence rather than on the Arabic alphabet. CALIMA
        writes every weak radical as `#`, so باع yields ب.و.ع and ب.ي.ع with identical
        support and the tie fell to codepoint order — بوع ("a fathom", 949 characters
        across both lexica) beat بيع ("selling", 13,160). Total article length
        separates a central root from a one-line gloss far better than entry count,
        which is 2 for nearly everything.
        """
        self._load()
        chars = self._weight.get(root, 0)
        return math.log1p(chars) / math.log1p(60_000) if chars else 0.0

    def _strip(self, stem: str) -> set[str]:
        """Every stem reachable by removing at most one prefix and one suffix."""
        out = {stem}
        for pre in ("",) + PREFIXES:
            if pre and not stem.startswith(pre):
                continue
            body = stem[len(pre):]
            for suf in ("",) + SUFFIXES:
                if suf and not body.endswith(suf):
                    continue
                cand = body[: len(body) - len(suf)] if suf else body
                if MIN_ROOT <= len(cand) <= MAX_ROOT:
                    out.add(cand)
        return out

    @functools.lru_cache(maxsize=8192)  # noqa: B019 - long-lived singleton
    def roots(self, word: str) -> list[RootCandidate]:
        if not word:
            return []
        surface = normalize_root(word)
        if not surface:
            return []

        found: dict[str, RootCandidate] = {}

        def offer(root: str, score: float, source: str) -> None:
            if root not in self.known_roots:
                return
            # Break ties on how much the corpus actually says about a root. Without
            # this the tie fell to codepoint order, so موه never surfaced for ماء and
            # بوع ("a fathom") outranked بيع ("selling"). Deliberately small: it
            # separates equals, it does not reorder tiers.
            score += 0.15 * self.corpus_weight(root)
            prev = found.get(root)
            if prev is None or score > prev.score:
                found[root] = RootCandidate(
                    score=round(score, 4), root=root, source=source, attested=True
                )

        # 1. The query is already a root.
        offer(surface, 1.0, "literal")

        # 2. The query is a printed headword. Exact, so it outranks any stemming.
        with self._lock:
            by_headword = self._conn.execute(
                "SELECT DISTINCT root FROM entries WHERE headword_norm = ? LIMIT 8",
                (normalize(word),),
            ).fetchall()
        for (root,) in by_headword:
            offer(root, 0.95, "corpus")

        # 3. Strip clitics and affixes, then apply the shape rules to every resulting
        #    stem — INCLUDING the surface itself. Skipping the unstripped surface made
        #    rules 4a-4d unreachable for any word with no strippable affix, so every
        #    faaʿil participle returned nothing: عالم, راكب, شاهد, طالب, صابر all → [].
        for stem in self._strip(surface):
            kept = len(stem) / len(surface)
            if stem != surface:
                offer(stem, 0.5 + 0.35 * kept, "stripped")

            # 4a. Derived forms carry a weak letter the root does not: كتاب is built
            #     from كتب, مفتاح from فتح, عالم from علم. Drop one weak letter.
            if 4 <= len(stem) <= 6:
                for i, ch in enumerate(stem):
                    if ch in WEAK and i >= 1:
                        offer(stem[:i] + stem[i + 1:], 0.55 + 0.3 * kept, "stripped")

            # 4b. Geminate roots: the doubled radical collapses in most surface forms,
            #     so الحل is from حلل and المد from مدد. Without this, rule 4c below
            #     supplied plausible-looking *hollow* roots instead (حال, حول, حيل for
            #     حلل) — the single largest error class on the offline path, missing
            #     383 of 460 geminate roots.
            if len(stem) == 2:
                offer(stem + stem[-1], 0.6 + 0.2 * kept, "stripped")

            # 4c. Hollow and defective roots: restore a weak radical the surface form
            #     elided (قال from قول). Only 2-3 letter stems into 3-letter roots, or
            #     this generates noise without bound.
            if len(stem) in (2, 3):
                for i in range(len(stem) + 1):
                    for w in WEAK:
                        cand = stem[:i] + w + stem[i:]
                        if len(cand) == 3:
                            offer(cand, 0.35 + 0.2 * kept, "stripped")

            # 4d. Reduplicated quadriliterals are filed under the geminate root by both
            #     lexica: زلزل appears under زلل, وسوس under وسس.
            if len(stem) == 4 and stem[0] == stem[2] and stem[1] == stem[3]:
                offer(stem[0] + stem[1] + stem[1], 0.6 + 0.2 * kept, "stripped")

            # 4e. Weak radicals surface as different letters than they are spelled with:
            #     ماء is written with ا and ء but its root is موه. Substituting across
            #     the weak set (including ه, which is not a `#` expansion) recovers
            #     these. Restricted to 3-letter stems to bound the search.
            if len(stem) == 3:
                positions = [i for i, ch in enumerate(stem) if ch in WEAK_SURFACE]
                if 1 <= len(positions) <= 2:
                    for combo in _weak_substitutions(stem, positions):
                        offer(combo, 0.4 + 0.15 * kept, "stripped")

        return sorted(found.values(), key=lambda c: (-c.score, c.root))
