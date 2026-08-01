"""CAMeL Tools (CALIMA) root analysis.

Server-only. `calima-msa-r13` is GPL-2 (derived from AraMorph), so nothing from it may
be embedded in the mobile app; the offline path uses `CorpusAnalyzer` instead.

Install without dragging in torch (which makes the venv 1.1 GB for no benefit here):

    pip install --no-deps camel-tools
    pip install cachetools pyrsistent regex requests tqdm docopt six dill \
                muddler emoji editdistance tabulate
    camel_data -i morphology-db-msa-r13
"""

from __future__ import annotations

import functools
import itertools
import logging
from typing import Any

from lughat.normalize import normalize_root
from . import RootCandidate

log = logging.getLogger(__name__)

#: CALIMA never spells a weak radical: `#` is the only way it can write one, and it
#: NEVER stands for a strong consonant. Across the whole database the radical
#: inventory is exactly `#` plus the 25 strong consonants — ا, و, ي and every hamza
#: form occur zero times as a radical. Expanding `#` with an unrestricted wildcard
#: therefore over-matches badly.
WEAK_RADICALS = ("ا", "و", "ي", "ء", "ؤ", "ئ")  # already in normalized form

#: Non-root markers that appear in the `root` field. `NTWS` is "non-templatic word
#: stem" (loanwords, most proper nouns); the rest come from non-database code paths.
SENTINELS = frozenset({"NTWS", "O", "PUNC", "DIGIT", "FOREIGN", ""})

#: An enumerated sentinel list is not enough. 104 distinct `root` values in CALIMA are
#: single letters or clitics (`ل`, `ه`, `ّكم`) that normalize to one or two characters.
#: Those letters also exist as corpus roots — Lisan has an article on the letter hāʾ —
#: so they come back *attested* at score 1.0 and hijack the result: `هذه` returned the
#: article on hāʾ, `أوائله` the article on lām. Reject on shape instead.
MIN_RADICALS = 3

#: `#` expansion is capped only to bound pathological input. It was previously 2, on
#: the stated grounds that more would blow up combinatorially — that was wrong. Across
#: the whole database the distribution of `#` per root is {0: 3800, 1: 1038, 2: 87,
#: 3: 1}, and the single 3-mask class `#.#.#` carries آية, آيات, أوى, آوى, مأوى and
#: every Arabic letter name. Excluding it made `آية` resolve to the article on hāʾ.
#: Expanding it costs 6**3 = 216 combinations, measured at 8 microseconds.
MAX_MASKED_RADICALS = 3


class CamelAnalyzer:
    """Lazily-loaded CALIMA analyzer.

    Loading costs ~1 s and ~390 MB resident, so the database is opened once and held.
    In FastAPI that means a lifespan singleton — never per request.
    """

    def __init__(self, db_name: str = "calima-msa-r13") -> None:
        self._db_name = db_name
        self._analyzer: Any | None = None
        self._unavailable: str | None = None

    @property
    def available(self) -> bool:
        return self._load() is not None

    @property
    def status(self) -> str:
        return "ready" if self.available else (self._unavailable or "unavailable")

    def _load(self) -> Any | None:
        if self._analyzer is not None or self._unavailable is not None:
            return self._analyzer
        try:
            from camel_tools.morphology.analyzer import Analyzer
            from camel_tools.morphology.database import MorphologyDB

            # flags='a' is analysis-only. 'r' adds ~360 MB for generation we never use.
            self._analyzer = Analyzer(MorphologyDB.builtin_db(self._db_name, "a"))
        except (ImportError, FileNotFoundError, OSError) as exc:
            # A fresh machine has the package but not the data files. Degrade to the
            # corpus analyzer rather than failing the whole search endpoint.
            self._unavailable = f"{type(exc).__name__}: {exc}"
            log.warning("CAMeL analyzer unavailable (%s); falling back to corpus lookup",
                        self._unavailable)
        return self._analyzer

    @staticmethod
    def _expand(dotted: str) -> list[str]:
        """`ق.ر.#` -> every normalized root it could denote.

        Segments are usually single letters but not always: ~1% of CALIMA roots are
        undotted consonant skeletons (`رثدكس` for أُرْثُودُكس). Joining and normalizing
        handles both without a special case.
        """
        segments = dotted.split(".")
        if sum(s == "#" for s in segments) > MAX_MASKED_RADICALS:
            return []
        choices = [WEAK_RADICALS if s == "#" else (s,) for s in segments]
        return [normalize_root("".join(combo)) for combo in itertools.product(*choices)]

    @functools.lru_cache(maxsize=8192)  # noqa: B019 - instance is a long-lived singleton
    def roots(self, word: str) -> list[RootCandidate]:
        analyzer = self._load()
        if analyzer is None or not word:
            return []

        try:
            analyses = analyzer.analyze(word)
        except Exception as exc:  # the analyzer raises on some odd inputs
            log.debug("analyze(%r) failed: %s", word, exc)
            return []
        if not analyses:
            return []  # out-of-vocabulary; `analyses[0]` here would raise IndexError

        # Support is counted per ROOT CLASS (the dotted string), not per expansion.
        # Counting per expansion inflates masked classes: a 1-`#` class with N analyses
        # puts N into each of six buckets while a fully specified class puts N into one,
        # so the mask sets the maximum and scales every correct root below 1.0. That is
        # how قرأ ended up ranking قرر ("to be cold") above قرا ("to read").
        #
        # Distinct lemmas rather than analysis rows: CALIMA emits many inflectional rows
        # per lemma, so row-counting rewards whichever reading has the richest paradigm.
        # For وعد it produced 21 rows for ع.د.د (reading the و as a proclitic) against 7
        # for the correct #.ع.د.
        classes: dict[str, set[str]] = {}
        for a in analyses:
            dotted = (a.get("root") or "").strip()
            if dotted in SENTINELS:
                continue
            classes.setdefault(dotted, set()).add(a.get("lex") or a.get("stem") or "")

        if not classes:
            return []
        top = max(len(v) for v in classes.values()) or 1

        best: dict[str, RootCandidate] = {}
        for dotted, lemmas in classes.items():
            masked = "#" in dotted
            expansions = [r for r in self._expand(dotted) if len(r) >= MIN_RADICALS]
            if not expansions:
                continue
            # Masked roots are speculative expansions, so they start lower.
            score = (len(lemmas) / top) * (0.55 if masked else 1.0)
            for root in expansions:
                prev = best.get(root)
                if prev is None or score > prev.score:
                    best[root] = RootCandidate(
                        score=score, root=root, source="camel", masked=masked
                    )

        return sorted(best.values(), key=lambda c: (-c.score, c.root))
