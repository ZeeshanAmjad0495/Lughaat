"""Shared machinery for per-dictionary parsers.

Each dictionary marks headwords differently, so the *detection* lives in a
per-book parser. What they share is mechanical: flatten the page array into one
character stream, split it at detected boundaries, and map each boundary back to
the volume and page it came from.

Splitting must happen on the concatenated stream, never page by page: in Taj
al-Arus 14,447 of 21,562 pages contain no headword marker at all because entry
bodies routinely run across page breaks.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field
from typing import Any, Iterator

# The only inline tag turath emits in page text.
SPAN_TAG = re.compile(r'<span data-type="title"[^>]*>|</span>')


@dataclass(frozen=True)
class Entry:
    """One dictionary entry, ready for the database.

    `body` keeps its original diacritics — normalization happens only at index time.
    """

    root: str  # normalized, despaced
    headword: str  # as printed
    body: str  # raw text, diacritics preserved
    logical_page: int  # 1-based index into pages[]; the stable citation anchor
    vol: str
    page: int | None  # printed page, nullable in the source
    breadcrumb: str | None = None


@dataclass
class ParseReport:
    """Non-fatal observations. Surfaced by the CLI; asserted on in tests."""

    detected: int = 0
    dropped_front_matter: int = 0
    dropped_stopword: int = 0
    dropped_prose: int = 0
    dropped_frequency: int = 0
    entries: int = 0
    unique_roots: int = 0
    recovered_vocalized: int = 0
    dropped_vocalized_unsupported: int = 0
    empty_bodies: int = 0
    synthesised_sections: list[str] = field(default_factory=list)
    repaired_roots: list[str] = field(default_factory=list)
    structure_warnings: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (
            f"detected={self.detected} kept={self.entries} "
            f"unique_roots={self.unique_roots} "
            f"dropped(front_matter={self.dropped_front_matter}, "
            f"stopword={self.dropped_stopword}, prose={self.dropped_prose}, "
            f"frequency={self.dropped_frequency}, "
            f"unsupported_vocalized={self.dropped_vocalized_unsupported}) "
            f"recovered_vocalized={self.recovered_vocalized} "
            f"empty_bodies={self.empty_bodies} "
            f"repaired={len(self.repaired_roots)} "
            f"warnings={len(self.structure_warnings)}"
        )


def _strip_marking_positions(text: str) -> tuple[str, list[tuple[int, int]]]:
    """Strip span tags, returning the clean text and each heading anchor's offset.

    `<span data-type="title" id=toc-N>` is the *only* link between the headings index
    and a character position in page text. Discarding the tags without first recording
    where they sat throws that away, leaving heading order resolvable only to page
    granularity — which is too coarse when several headings share a page.
    """
    out: list[str] = []
    marks: list[tuple[int, int]] = []
    length = 0
    pos = 0
    for m in SPAN_TAG.finditer(text):
        chunk = text[pos:m.start()]
        out.append(chunk)
        length += len(chunk)
        toc = re.search(r"toc-(\d+)", m.group(0))
        if toc:
            marks.append((length, int(toc.group(1))))
        pos = m.end()
    out.append(text[pos:])
    return "".join(out), marks


#: The printed edition's footnote rule. Everything below it on a page is the modern
#: editor's apparatus, not the lexicographer's text.
FOOTNOTE_RULE = re.compile(r"\n_{3,}\n")


class PageStream:
    """The book's pages as one string, with offsets mapped back to pages.

    Editorial footnotes are separated out rather than concatenated into the stream.
    Leaving them in put the apparatus inside entry bodies — 51.2% of al-Sihah entries
    and 28.2% of Lisan's — where it both severed sentences mid-quotation and, because
    an entry beginning low on a page inherits the notes of entries above it, attached
    31.1% of note blocks to the wrong root. Indexing them made a 12th-century editor's
    citations searchable inside a 10th-century lexicon.

    Notes are kept per *page*, which is the only attribution the source actually
    supports: the rule marks a page foot, not an entry boundary.
    """

    def __init__(self, book: dict[str, Any]) -> None:
        self.pages: list[dict[str, Any]] = book["pages"]
        self._starts: list[int] = []
        #: (stream offset, 1-based index into indexes.headings)
        self.marks: list[tuple[int, int]] = []
        #: logical page (1-based) -> editorial footnote block, verbatim
        self.notes: dict[int, str] = {}
        texts: list[str] = []
        pos = 0
        for i, p in enumerate(self.pages, start=1):
            clean, marks = _strip_marking_positions(p["text"])
            split = FOOTNOTE_RULE.search(clean)
            if split:
                note = clean[split.end():].strip()
                clean = clean[: split.start()]
                if note:
                    self.notes[i] = note
            self._starts.append(pos)
            # Anchors inside the apparatus are spurious; keep only main-text ones.
            self.marks.extend((pos + off, tid) for off, tid in marks if off <= len(clean))
            texts.append(clean)
            pos += len(clean) + 1  # +1 for the joining newline
        self.text = "\n".join(texts)

    def logical_page(self, offset: int) -> int:
        """1-based logical page containing `offset`."""
        return bisect.bisect_right(self._starts, offset)

    def locate(self, offset: int) -> tuple[int, str, int | None]:
        """(logical_page, vol, printed_page) for a character offset."""
        lp = self.logical_page(offset)
        p = self.pages[lp - 1]
        return lp, str(p.get("vol", "")), p.get("page")

    def page_start(self, logical_page: int) -> int:
        return self._starts[logical_page - 1]


class Breadcrumbs:
    """Resolve the باب / فصل context for a character offset in the stream.

    Anchored on `id=toc-N` span positions rather than `heading.page`, because several
    headings routinely share one page: in Lisan, `فصل الباء` opens partway down the
    same page where `فصل الهمزة` entries are still running. Page-granular lookup
    mis-assigns every entry that precedes a mid-page section break.

    Headings whose span is absent from the text (a handful in al-Sihah) fall back to
    the start of their recorded page, which is the best available anchor.
    """

    def __init__(
        self,
        headings: list[dict[str, Any]],
        stream: "PageStream",
        max_level: int = 2,
        extra: list[tuple[int, int, str]] | None = None,
    ) -> None:
        """`extra` injects synthesised (offset, level, title) sections.

        Used where the source's own index is incomplete: Lisan has no level-1 heading
        for ث or ح at all, so ~450 entries inherit the previous letter's باب and can
        never satisfy a constraint derived from it.
        """
        by_index = {tid: off for off, tid in stream.marks}
        anchored: list[tuple[int, int, str]] = list(extra or [])  # (offset, level, title)
        for i, h in enumerate(headings, start=1):
            level, title = h.get("level") or 0, str(h.get("title") or "").strip()
            if not title or level > max_level:
                continue
            # Some level-2 nodes in al-Sihah's باب الالف اللينة are entry headwords
            # ('[إذا]'), not sections. Using them as breadcrumbs pointed 21 entries at
            # a different root's headword.
            if re.fullmatch(r"\[.+\]", title):
                continue
            offset = by_index.get(i)
            if offset is None:
                page = h.get("page") or 1
                offset = stream.page_start(min(max(page, 1), len(stream.pages)))
            anchored.append((offset, level, title))

        anchored.sort(key=lambda x: (x[0], x[1]))
        self._offsets: list[int] = []
        self._crumbs: list[str] = []
        stack: dict[int, str] = {}
        for offset, level, title in anchored:
            stack[level] = title
            for deeper in [k for k in stack if k > level]:
                del stack[deeper]
            self._offsets.append(offset)
            self._crumbs.append(" > ".join(stack[k] for k in sorted(stack)))

    def at(self, offset: int) -> str | None:
        i = bisect.bisect_right(self._offsets, offset) - 1
        return self._crumbs[i] if i >= 0 else None


def split_entries(
    stream: PageStream,
    matches: list[re.Match[str]],
    *,
    headword_of: "callable[[re.Match[str]], str]",
    root_of: "callable[[re.Match[str]], str]",
    breadcrumbs: Breadcrumbs | None = None,
) -> Iterator[Entry]:
    """Turn ordered boundary matches into entries spanning to the next boundary."""
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(stream.text)
        body = stream.text[m.end():end].strip()
        if not body:
            # A headword immediately followed by the next one carries no article;
            # emitting it would put an unusable stub in the search index.
            continue
        lp, vol, page = stream.locate(m.start())
        yield Entry(
            root=root_of(m),
            headword=headword_of(m),
            body=body,
            logical_page=lp,
            vol=vol,
            page=page,
            breadcrumb=breadcrumbs.at(m.start()) if breadcrumbs else None,
        )


#: Arabic letter *names* as they appear in باب/فصل headings, mapped to the radical
#: they denote — already normalized, so values are comparable to `Entry.root`.
#: Section titles name the letter ("فصل الهمزة" = the section of hamza) rather than
#: spelling it, so the radical cannot be recovered by slicing the title.
#: Keys are already normalized (so ة -> ه, أ -> ا). Most names end in a hamza
#: (الباء = al-baaʾ); the bare-alef spellings are accepted too because the books are
#: not consistent about it.
LETTER_NAMES: dict[str, str] = {
    "همزه": "ا", "الف": "ا", "الفات": "ا",
    "باء": "ب", "با": "ب",
    "تاء": "ت", "تا": "ت",
    "ثاء": "ث", "ثا": "ث",
    "جيم": "ج",
    "حاء": "ح", "حا": "ح",
    "خاء": "خ", "خا": "خ",
    "دال": "د",
    "ذال": "ذ",
    "راء": "ر", "را": "ر",
    "زاي": "ز", "زاء": "ز", "زا": "ز",
    "سين": "س",
    "شين": "ش",
    "صاد": "ص",
    "ضاد": "ض",
    "طاء": "ط", "طا": "ط",
    "ظاء": "ظ", "ظا": "ظ",
    "عين": "ع",
    "غين": "غ",
    "فاء": "ف", "فا": "ف",
    "قاف": "ق",
    "كاف": "ك",
    "لام": "ل", "لالف": "ل",
    "ميم": "م",
    "نون": "ن",
    "هاء": "ه", "ها": "ه",
    "واو": "و",
    "ياء": "ي", "يا": "ي",
}


def radical_of_section(title: str | None) -> str | None:
    """Radical denoted by a باب/فصل/حرف heading title, or None if unrecognised.

    Three shapes occur and all three must work, because a silent None here disables
    the structural check that catches missed and bogus headwords:

    * a *named* letter — `فصل الثاء المثلثة`, with qualifier suffixes the books use
      to disambiguate homophones (المثلثة / المهملة / المعجمة);
    * a *bare* letter — every one of Lisan's 29 level-1 headings is just `د` or `ر`;
    * either of the above with trailing punctuation — `باب الباء:`.

    `و- ي` (Lisan's combined waw/ya section) resolves to its first letter.
    """
    if not title:
        return None
    from lughat.normalize import normalize

    cleaned = normalize(title)
    # Punctuation is not stripped by normalize(), and 'الباء:' is not a table key.
    cleaned = re.sub(r"[^\w\sء-ي]", " ", cleaned)

    letters = [c for c in cleaned if "ء" <= c <= "ي"]
    words = cleaned.split()

    # Bare-letter heading: one Arabic letter, nothing else. Covers 'د', 'أ', 'و- ي'.
    if len(words) == 1 and len(words[0]) == 1 and len(letters) == 1:
        return letters[0]
    if len(letters) <= 2 and words and all(len(w) <= 2 for w in words):
        return letters[0] if letters else None

    for w in words:
        w = w.removeprefix("ال")
        if w in LETTER_NAMES:
            return LETTER_NAMES[w]
    return None


def printed_page_index(book: dict[str, Any]) -> list[tuple[str, int, int]]:
    """Build (vol, printed_page) -> logical_page, allowing repeats.

    Deliberately not `indexes.print_pg_to_pg`: that is a lossy first-occurrence map.
    turath splits a single printed page into two or three logical pages, so one
    (vol, printed_page) key legitimately maps to several. In al-Sihah 5,079 non-null
    entries collapse to 2,544 keys, stranding 2,535 logical pages. Lisan happens to be
    a clean bijection and would mask the bug in testing.
    """
    out: list[tuple[str, int, int]] = []
    for i, p in enumerate(book["pages"], start=1):
        page = p.get("page")
        if page is not None:
            out.append((str(p.get("vol", "")), int(page), i))
    return out
