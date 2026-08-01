"""Parser for Lisan al-Arab (لسان العرب), turath book 1687.

Lisan is the hard case. Its headings index is useless for entries — 760 headings
for roughly 9,000 roots, and they are letter/فصل section markers, not headwords.

Roots exist only in the running page text, as line-initial **unvocalized** tokens
followed by a colon. The body around them is fully vocalized, so the *absence* of
harakat is what makes a headword identifiable at all. `[ء-غف-ي]` is therefore
deliberate: it spans the Arabic letters while excluding tatweel (U+0640) and every
harakat codepoint from U+064B up. Widening it to `[ء-ي]` would match vocalized
prose and flood the output.

Organisation: L1 headings are single letters (the *last* radical); L2 `فصل X` gives
the *first* radical.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from lughat.normalize import normalize, normalize_root, strip_tashkeel
from .base import (Breadcrumbs, Entry, PageStream, ParseReport,
                   radical_of_section, split_entries)

BOOK_ID = 1687
SLUG = "lisan-al-arab"

#: Line-initial token followed by a colon. The colon is sometimes pushed onto the
#: *next* line — the whole final chapter (حرف الألف اللينة, 68 pages) is typeset that
#: way, and requiring a same-line colon collapsed all 35 of its entries into one
#: 232,644-character row.
#: A few headwords are preceded by editorial punctuation at the line start
#: (غضب، كرخ، نحر), so a leading punctuation run is skipped before the token.
CANDIDATE_RE = re.compile(r"^[«»()\[\]،؛.\-\*]*(\S{1,15})[ \t]*(?:\n[ \t]*)?:\s", re.M)

#: Kept for reference and tests: the original unvocalized-only detector. It is sound
#: but incomplete — turath vocalizes headwords across long stretches (`جَعَلَ:`), so
#: this alone missed 443 roots (جعل، جسم، غضب، وهب …) and glued their articles onto
#: whatever entry preceded them.
ROOT_RE = re.compile(r"^([ء-غف-ي]{2,7}):\s", re.M)

#: A handful of headwords (غضب، نحر، كرخ) sit mid-line, directly after the previous
#: article's closing punctuation: `. غضب: الغَضَبُ: نَقِيضُ الرِّضَا`. This pass is
#: deliberately stricter than the line-initial one — unvocalized tokens only, via the
#: character class — because an unanchored match against fully vocalized prose is far
#: more likely to be spurious.
MIDLINE_RE = re.compile(r"(?<=[.؟!])[ \t]+([ء-غف-ي]{2,7}):\s")

ARABIC_ONLY = re.compile(r"[ء-ي]+")

#: Prose and proper nouns that pass the structural test by coincidence, so the section
#: check cannot remove them. `طاووس` and `عمرو` are transmitter names; the rest are
#: ordinary verbs and particles. Each one left in splits a genuine article in two.
HARD_STOPWORDS = frozenset({
    "طاووس", "طاؤوس", "عمرو", "وتقول", "تقول", "يريد", "ويريد", "النخعي",
    "وقرئ", "قرئ", "قالوا", "وقالوا", "فقال", "وقولها", "يعني", "ويعني",
})

#: Function words and editorial labels that satisfy the pattern but are not headwords.
#: Derived from inspecting every token detected more than once, plus the line-initial
#: discourse markers Lisan uses to introduce citations.
STOPWORDS = frozenset({
    "قال", "وقال", "قالت", "قلت", "يقول", "قوله", "وقوله", "قيل", "وقيل",
    "ويقال", "يقال", "وروى", "ويروى", "وأنشد", "أنشد", "وفي", "ومنه", "منها",
    "وهو", "وهي", "وقد", "أي", "الاسم", "الواحد", "والجمع", "الجمع", "وقالوا",
    "ابن", "أبو", "الأزهري", "الليث", "الجوهري", "التهذيب", "المحكم", "ابن الأعرابي",
    "المؤلف", "الناشر", "الطبعة", "الكتاب", "تحقيق", "عدد", "الأجزاء",
})


def _body_start_page(book: dict[str, Any]) -> int:
    """Logical page where the dictionary body begins.

    Lisan opens with publisher and author front matter whose title-page fields
    (`المؤلف:`, `الناشر:`, `الطبعة:`) match the root pattern exactly. Rather than
    blacklisting them by spelling, cut structurally at the first level-1 heading
    whose title is a single Arabic letter — the first real letter-section. For book
    1687 that is `أ` at logical page 23.
    """
    candidates = [
        p
        for h in book["indexes"]["headings"]
        if h.get("level") == 1 and len(str(h.get("title") or "").strip()) == 1
        # Reject non-positive pages: `page_start(0)` indexes _starts[-1], silently
        # placing the cutoff at the START OF THE LAST PAGE and discarding the book.
        for p in [h.get("page")]
        if isinstance(p, int) and p >= 1
    ]
    if not candidates:
        raise ValueError(
            "no level-1 single-letter heading found — cannot locate the body start. "
            "Refusing to guess: a wrong cutoff silently turns front matter into entries."
        )
    return min(candidates)


def _fasl_radical(crumb: str | None) -> str | None:
    """First-radical constraint implied by the entry's enclosing فصل, if resolvable."""
    if not crumb or " > " not in crumb:
        return None
    return radical_of_section(crumb.split(" > ", 1)[1])


def _bab_radical(crumb: str | None) -> str | None:
    """Last-radical constraint implied by the entry's enclosing باب, if resolvable."""
    if not crumb:
        return None
    return radical_of_section(crumb.split(" > ", 1)[0])


def _fits_section(root: str, crumb: str | None) -> bool:
    """Whether `root` is consistent with either radical its section implies.

    Lisan files entries by *last* radical (the level-1 letter) then *first* radical
    (فصل). Satisfying either is evidence of a genuine headword; satisfying neither
    marks running prose that happens to end in a colon.

    The ث and ح sections are exempt: book 1687's headings index has **no level-1
    entry** for either letter (it jumps ت -> ج -> خ), so those ~450 entries inherit
    the previous letter's breadcrumb and cannot satisfy a constraint derived from it.
    Rejecting them would discard real content to remove noise.
    """
    if root.endswith(("ث", "ح")):
        return True
    fasl, bab = _fasl_radical(crumb), _bab_radical(crumb)
    return bool((fasl and root.startswith(fasl)) or (bab and root.endswith(bab)))


def parse(book: dict[str, Any]) -> tuple[list[Entry], ParseReport]:
    stream = PageStream(book)
    crumbs = Breadcrumbs(book["indexes"]["headings"], stream)
    report = ParseReport()

    cutoff = stream.page_start(_body_start_page(book))

    # Merge both passes in document order, preferring the line-initial match when the
    # two overlap. split_entries requires strictly increasing, non-overlapping bounds.
    seen_starts: set[int] = set()
    matches: list[re.Match[str]] = []
    for m in sorted(
        list(CANDIDATE_RE.finditer(stream.text)) + list(MIDLINE_RE.finditer(stream.text)),
        key=lambda x: (x.start(), x.start(1)),
    ):
        if m.start(1) in seen_starts:
            continue
        seen_starts.add(m.start(1))
        matches.append(m)

    kept: list[re.Match[str]] = []
    forms: dict[int, tuple[str, str]] = {}  # match start -> (headword, root)

    for m in matches:
        raw = m.group(1)
        if raw in HARD_STOPWORDS or strip_tashkeel(raw) in HARD_STOPWORDS:
            report.dropped_stopword += 1
            continue
        bare = strip_tashkeel(raw).strip("ًٌٍَُِّْـ")
        if not ARABIC_ONLY.fullmatch(bare) or not 1 <= len(bare) <= 7:
            continue  # not headword-shaped at all; not a "drop", just noise
        report.detected += 1

        if m.start() < cutoff:
            report.dropped_front_matter += 1
            continue

        root = normalize_root(bare)
        crumb = crumbs.at(m.start())
        fasl = _fasl_radical(crumb)
        fits_fasl = bool(fasl and root.startswith(fasl))
        fits_section = fits_fasl

        # Prose that happens to end in a colon fits neither radical constraint:
        # وتقول، يريد، الجلحات، لعاشرة, plus transmitter names عمرو and طاووس. Left in,
        # each one splits a real article in half — root سمع was truncated from
        # ~19,500 characters to 1,469 by exactly this.
        if not _fits_section(root, crumb):
            report.dropped_prose += 1
            continue

        # A stopword that satisfies its section is a real headword, not a discourse
        # marker: عدد، وقد، قيل، قلت، أبن، وفى are all genuine roots that the raw
        # spelling-based list was swallowing. Compare unnormalized, or أبن/ابن and
        # وفى/وفي collide with each other.
        if raw in STOPWORDS or bare in STOPWORDS:
            if not fits_section:
                report.dropped_stopword += 1
                continue

        # Vocalized candidates need structural support. Body text is fully vocalized,
        # so `\S+:` alone would match ordinary prose; requiring the first radical to
        # match the enclosing فصل is what separates a real headword from a sentence.
        if raw != bare and not fits_section:
            report.dropped_vocalized_unsupported += 1
            continue
        if raw != bare:
            report.recovered_vocalized += 1

        forms[m.start()] = (bare, root)
        kept.append(m)

    entries = list(
        split_entries(
            stream,
            kept,
            headword_of=lambda m: forms[m.start()][0],
            root_of=lambda m: forms[m.start()][1],
            breadcrumbs=crumbs,
        )
    )

    report.entries = len(entries)
    report.unique_roots = len({e.root for e in entries})
    report.empty_bodies = sum(1 for e in entries if not e.body)

    # Structural invariant, recorded but NOT enforced: Lisan orders entries by *last*
    # radical (the level-1 letter section) then *first* radical (فصل). Filtering on
    # this would discard real entries — فصل headings sometimes sit after the first
    # roots of their own section — so violations are reported, not dropped.
    for e in entries:
        parts = (e.breadcrumb or "").split(" > ")
        last_radical = radical_of_section(parts[0]) if parts else None
        first_radical = radical_of_section(parts[1]) if len(parts) > 1 else None
        if not e.root:
            continue
        if first_radical and not e.root.startswith(first_radical):
            report.structure_warnings.append(
                f"{e.root!r} does not start with {first_radical!r} "
                f"(crumb {e.breadcrumb!r}, logical page {e.logical_page})"
            )
        elif last_radical and not e.root.endswith(last_radical):
            report.structure_warnings.append(
                f"{e.root!r} does not end with {last_radical!r} "
                f"(crumb {e.breadcrumb!r}, logical page {e.logical_page})"
            )
    return entries, report


if __name__ == "__main__":
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from ingest.turath import load_book

    book, _ = load_book(Path(f"corpus/{SLUG}/raw.json"))
    entries, report = parse(book)
    print(report.summary())
    print(f"body starts at logical page {_body_start_page(book)}")
    for e in entries[:3]:
        print(f"\n[{e.root}] {e.headword}  vol={e.vol} p={e.page} logical={e.logical_page}")
        print(f"  crumb: {e.breadcrumb}")
        print(f"  body : {e.body[:160]}...")
