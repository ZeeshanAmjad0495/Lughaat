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


#: Letters the lexica FILE together even though they are distinct characters.
#: باب الهمزة holds every hamza-bearing root, so ء, ؤ and ئ belong with ا there — our
#: normalization folds أ/إ/آ to ا but leaves the carrier forms alone, and comparing the
#: raw letters made 1,231 correctly-filed entries look misfiled.
FILING_EQUIV: tuple[frozenset[str], ...] = (
    frozenset("اءؤئ"),
    frozenset("وي"),   # Lisan's final section is the combined 'و- ي'
)


def _same_filing_letter(a: str, b: str) -> bool:
    if a == b:
        return True
    return any(a in group and b in group for group in FILING_EQUIV)


def _starts_with(root: str, radical: str) -> bool:
    return bool(root) and _same_filing_letter(root[0], radical)


def _ends_with(root: str, radical: str) -> bool:
    return bool(root) and _same_filing_letter(root[-1], radical)


def _fits_section(root: str, crumb: str | None) -> bool:
    """Whether `root` is consistent with either radical its section implies.

    Lisan files entries by *last* radical (the level-1 letter) then *first* radical
    (فصل). Satisfying either is evidence of a genuine headword; satisfying neither
    marks running prose that happens to end in a colon.
    """
    fasl, bab = _fasl_radical(crumb), _bab_radical(crumb)
    return bool((fasl and _starts_with(root, fasl)) or (bab and _ends_with(root, bab)))


def _fits_both(root: str, crumb: str | None) -> bool:
    """Stricter: consistent with BOTH radicals its section implies."""
    fasl, bab = _fasl_radical(crumb), _bab_radical(crumb)
    return bool(fasl and bab and _starts_with(root, fasl) and _ends_with(root, bab))


#: A genuine root heads at most this many entries. Measured on book 1687: 9,279 roots
#: occur once, 170 twice, 14 three times — then a junk tail (قال ×99, ويقال ×31,
#: عمر ×30, علي ×17) of discourse markers and transmitter names.
MAX_ENTRIES_PER_ROOT = 3

#: How much of the body to search for the headword. A dictionary entry names its own
#: headword in its opening words; a mid-article fragment does not.
OPENING_CHARS = 80


def _names_itself(root: str, body: str) -> bool:
    """Whether the entry's opening actually mentions its own headword."""
    return root in normalize_root(strip_tashkeel(body[:OPENING_CHARS]))


def _is_plausible_root(root: str) -> bool:
    """Reject shapes no Arabic root takes.

    Two classes leaked in and inflated the root count:

    * **Single letters** — the باب headings themselves (ب، ت، ث …). The one exception
      is ا, which really is an entry in the final الألف اللينة chapter of particles.
    * **The definite article plus a word** — الاصمعي, الكسائي, المغيره are names, not
      roots. Short ال-initial roots are genuine (ألب, ألف), so the cut is on length:
      a root beginning with ال and five letters or more is an article plus a noun.
    """
    if len(root) == 1:
        return root == "ا"
    if root.startswith("ال") and len(root) >= 5:
        return False
    return True


#: The alphabetical order Lisan files its باب sections in, by last radical. Used to
#: detect letters the source's index omits entirely.
BAB_ORDER = "ابتثجحخدذرزسشصضطظعغفقكلمنهوي"


def _missing_babs(stream, matches, cutoff, crumbs) -> list[tuple[int, int, str]]:
    """Synthesise level-1 sections for letters the source index skips.

    Detected structurally rather than hard-coded: walk the باب letters the index *does*
    provide, and for each gap in the alphabetical sequence, find the run of candidate
    roots ending in the missing letter and open a section at the first of them.
    """
    present: dict[str, int] = {}
    for m in matches:
        crumb = crumbs.at(m.start())
        bab = _bab_radical(crumb)
        if bab and bab not in present:
            present[bab] = m.start()
    if len(present) < 4:
        return []

    ordered = [c for c in BAB_ORDER if c in present]
    out: list[tuple[int, int, str]] = []
    for i, letter in enumerate(BAB_ORDER):
        if letter in present:
            continue
        # Only fill a gap that sits BETWEEN two sections we actually have.
        before = [c for c in BAB_ORDER[:i] if c in present]
        after = [c for c in BAB_ORDER[i + 1:] if c in present]
        if not before or not after:
            continue
        lo, hi = present[before[-1]], present[after[0]]
        if lo >= hi:
            continue
        # Open the section where a RUN of same-final-radical roots begins, not at the
        # first stray occurrence. Opening on the first hit put the synthesised ث
        # section inside باب التاء, so every ت-final root after it (بيت، بهت، بخت …)
        # inherited باب ث, failed the radical test, and was discarded as prose. The
        # fix for a missing section must not cost the section before it.
        window = [
            (m.start(), normalize_root(strip_tashkeel(m.group(1)).strip("ًٌٍَُِّْـ")))
            for m in matches
            if lo < m.start() < hi and m.start() >= cutoff
        ]
        window = [(pos, r) for pos, r in window if r and ARABIC_ONLY.fullmatch(r)]

        RUN, NEEDED = 10, 6
        first = None
        for i in range(len(window) - RUN + 1):
            hits = sum(1 for _, r in window[i:i + RUN] if _ends_with(r, letter))
            if hits >= NEEDED and _ends_with(window[i][1], letter):
                first = window[i][0]
                break
        if first is not None:
            out.append((first, 1, letter))
    return out


# NOTE: synthesising the missing فصل sections the same way was tried and REVERTED.
# Run-detection has to operate on raw candidate matches, which still include prose, so
# it opened bogus sections (`فصل و` repeatedly); those then satisfied _fits_section for
# more junk. Measured: entries 9,647 -> 10,228, warnings 1,171 -> 2,434, and acceptance
# roots lost. The باب-level synthesis above works because a باب gap is detectable from
# the heading sequence itself rather than from the data being filtered.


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

    # Restore the باب sections the source index omits, then rebuild the breadcrumbs
    # against them. Book 1687 jumps ت -> ج -> خ, so every ث- and ح-final root inherited
    # the wrong letter and no radical constraint could be applied to ~450 entries.
    synthetic = _missing_babs(stream, matches, cutoff, crumbs)
    if synthetic:
        crumbs = Breadcrumbs(book["indexes"]["headings"], stream, extra=synthetic)
        report.synthesised_sections = [t for _, _, t in synthetic]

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
        if not _is_plausible_root(root):
            report.dropped_prose += 1
            continue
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

    # A genuine root heads at most a handful of entries. Anything past that is a
    # discourse marker or a transmitter name that the radical test lets through by
    # coincidence — قال passes because it does start with ق and end with ل. Those
    # false positives do not merely add junk: each one SPLITS the article it sits
    # inside, so قال held 99 entries totalling tens of thousands of characters cut out
    # of their real roots.
    #
    # Structural, not a spelling list: a real headword also names itself in its
    # opening words, which a mid-article fragment never does.
    from collections import Counter

    counts = Counter(e.root for e in entries)
    frequent = {r for r, n in counts.items() if n > MAX_ENTRIES_PER_ROOT}
    if frequent:
        before = len(entries)
        entries = [
            e for e in entries
            if e.root not in frequent
            or (_fits_both(e.root, e.breadcrumb) and _names_itself(e.root, e.body))
        ]
        report.dropped_frequency = before - len(entries)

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
        if first_radical and not _starts_with(e.root, first_radical):
            report.structure_warnings.append(
                f"{e.root!r} does not start with {first_radical!r} "
                f"(crumb {e.breadcrumb!r}, logical page {e.logical_page})"
            )
        elif last_radical and not _ends_with(e.root, last_radical):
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
