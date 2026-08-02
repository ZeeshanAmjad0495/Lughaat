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

from lughat.normalize import normalize, normalize_root, strip_tashkeel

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

#: Roots the printed source gets wrong: the bracket says one word, the article defines
#: another. Every case is a dot confusion (ب/ي/ت/ث/ن and ج/ح/خ are the same skeleton),
#: which is what a digitisation of an old print gets wrong.
#:
#: Keyed by (logical page, printed root) so a correction is exact and cannot fire on a
#: similar-looking entry elsewhere. Every pair below was verified by reading the raw
#: page text; `headword` still records the bracket as printed, so the repair is visible.
#:
#: This is a hand-verified table ON PURPOSE. Three generations of automatic detector
#: were tried — substring, first-word prefix, and whole-body rasm frequency — and
#: produced 114, 95 and 43 "corrections" respectively, the overwhelming majority of
#: them wrong (`كتب -> كتت`, `بعث -> بغث`, `حدث -> حدي`). Geminate roots collapse in
#: their own articles (ر.ب.ب surfaces as الرَّبُّ), so "the root is absent from its own
#: text" is not the signal it appears to be. Silently rewriting a correct root is worse
#: than leaving a wrong one visible.
ROOT_OVERRIDES: dict[tuple[int, str], str] = {
    (3106, "برق"): "يرق",    # اليرقان مثل الارقان
    (3293, "جبل"): "جيل",    # جيل من الناس
    (2669, "خلف"): "خطف",    # الخطف: الاستلاب
    (1218, "حور"): "جور",    # الجور: الميل عن القصد
    (3803, "دمم"): "دلهم",   # ليلة مدلهمة
    (4089, "بسم"): "يسم",    # الياسمين معروف
    (4169, "حلق"): "حلقن",   # حلقن البسر
}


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

    # Correct roots the article itself contradicts. `headword` keeps the printed form,
    # so the repair is visible rather than silent — that is what the two columns are for.
    repaired = []
    fixed: list[Entry] = []
    for e in entries:
        better = ROOT_OVERRIDES.get((e.logical_page, e.root))
        if better:
            repaired.append(f"{e.root} -> {better} (logical page {e.logical_page})")
            e = Entry(root=better, headword=e.headword, body=e.body,
                      logical_page=e.logical_page, vol=e.vol, page=e.page,
                      breadcrumb=e.breadcrumb)
        fixed.append(e)
    entries = fixed
    report.repaired_roots = repaired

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
