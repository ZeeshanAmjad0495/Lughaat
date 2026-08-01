"""Parser for al-Sihah (الصحاح تاج اللغة وصحاح العربية), turath book 23235.

Al-Sihah is the easy case: roots are printed in square brackets at the start of a
line, and the headings index agrees with them. The bracket regex is still the
primary detector rather than the headings index, because ~24 roots have missing or
mis-anchored `<span data-type="title">` markup — some spans nest malformedly, e.g.
`<span id=toc-1267>باب<span id=toc-1269> الخ</span>اء:</span>`. Text is the ground
truth; headings supply only the باب/فصل breadcrumb.

Organisation of the book: باب = *last* radical, فصل = *first* radical.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from lughat.normalize import normalize_root

ARABIC_ONLY = __import__('re').compile(r'[ء-ي]+')
from .base import Breadcrumbs, Entry, PageStream, ParseReport, split_entries

BOOK_ID = 23235
SLUG = "al-sihah"

#: Line-initial bracketed headword. Deliberately permissive inside the brackets: a
#: strict `[ء-ي]{2,7}` missed 18 real headwords whose bracket also contains a footnote
#: marker (`[بربخ (١)]`), harakat (`[آدَ]`), a space (`[ط س]`), or a single letter
#: (`[آ]`, `[و]`). Their articles were absorbed into the preceding entry instead.
ROOT_RE = re.compile(r"^\[([^\]\n]{1,20})\]", re.M)

#: Trailing editorial footnote marker inside a bracket: `[بربخ (١)]`.
NOTE_MARKER = re.compile(r"\s*\([٠-٩\d]+\)\s*$")

#: A bracket introduced by `مادة` ("entry/root X") is a cross-reference inside running
#: text, not a headword. Five of them forged entries and truncated the real ones they
#: were sitting in (`أمس` was cut to 137 characters).
CROSS_REF = re.compile(r"مادة\s*$")

#: Bracketed tokens that are structural, not headwords.
STOPWORDS = frozenset({"باب", "فصل", "تتمة", "خاتمة"})


def parse(book: dict[str, Any]) -> tuple[list[Entry], ParseReport]:
    stream = PageStream(book)
    crumbs = Breadcrumbs(book["indexes"]["headings"], stream)
    report = ParseReport()

    matches = list(ROOT_RE.finditer(stream.text))
    kept: list[re.Match[str]] = []
    forms: dict[int, tuple[str, str]] = {}

    for m in matches:
        inner = NOTE_MARKER.sub("", m.group(1)).strip()
        root = normalize_root(inner)  # strips harakat and despaces `[ط س]`
        if not root or not ARABIC_ONLY.fullmatch(root) or len(root) > 7:
            continue
        report.detected += 1

        if inner in STOPWORDS or root in STOPWORDS:
            report.dropped_stopword += 1
            continue

        # Reject `... من مادة\n[ألس]` — a cross-reference, not a new headword.
        line_start = stream.text.rfind("\n", 0, m.start()) + 1
        prev_line = stream.text[stream.text.rfind("\n", 0, line_start - 1) + 1: line_start - 1]
        if CROSS_REF.search(prev_line):
            report.dropped_prose += 1
            continue

        forms[m.start()] = (inner, root)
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
    for e in entries:
        if not e.root:
            report.structure_warnings.append(f"empty root at logical page {e.logical_page}")
    return entries, report


if __name__ == "__main__":
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from ingest.turath import load_book

    book, _ = load_book(Path(f"corpus/{SLUG}/raw.json"))
    entries, report = parse(book)
    print(report.summary())
    for e in entries[:3]:
        print(f"\n[{e.root}] {e.headword}  vol={e.vol} p={e.page} logical={e.logical_page}")
        print(f"  crumb: {e.breadcrumb}")
        print(f"  body : {e.body[:160]}...")
