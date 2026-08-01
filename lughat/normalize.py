"""Arabic normalization — the single source of truth for matching.

Normalized forms are used *only* for matching. Original text is always stored
unchanged; nothing here is ever applied to text destined for display.

This function has a twin: the Expo app performs offline search on-device in
TypeScript and must produce byte-identical output, or online and offline search
silently disagree. `tests/fixtures/normalize_vectors.json` is the contract between
them and is exercised by both test suites.

Parity notes (why the implementation looks over-careful):

* Case folding is deliberately restricted to ASCII A-Z. Python's `str.casefold()`
  and JavaScript's `toLowerCase()` disagree on characters like `ß` and Turkish
  dotted/dotless i. ASCII-only folding is provably identical in both languages, and
  the corpus needs case folding solely for Lane's English.
* `str.translate` with an explicit table is used instead of regex substitution so the
  rule set stays declarative data that a TS port can consume directly.
"""

from __future__ import annotations

import json
import unicodedata
from pathlib import Path

# --- Rule data. Keep declarative: the TS port mirrors these tables verbatim. ---

# Harakat and Quranic marks: U+064B..U+065F, plus superscript alef U+0670.
TASHKEEL: tuple[str, ...] = tuple(chr(c) for c in range(0x064B, 0x0660)) + ("ٰ",)

TATWEEL = "ـ"  # kashida, a pure display elongation

# Letter unifications required by the spec.
LETTER_MAP: dict[str, str] = {
    "أ": "ا",  # أ -> ا
    "إ": "ا",  # إ -> ا
    "آ": "ا",  # آ -> ا
    "ٱ": "ا",  # ٱ -> ا  (alef wasla)
    "ى": "ي",  # ى -> ي
    "ة": "ه",  # ة -> ه
}

# Bidi controls and zero-width joiners. Invisible, but they split tokens.
#: C0 controls. A NUL is the important one: it terminates the FTS5 expression at the
#: C-string level, so the closing quote `_fts_phrase` appends is never seen and SQLite
#: raises "unterminated string" — a 500 from a single %00 in the query.
CONTROLS: tuple[str, ...] = tuple(chr(c) for c in range(0x00, 0x20) if c not in (0x09, 0x0A, 0x0D))

INVISIBLE: tuple[str, ...] = (
    "​", "‌", "‍", "‎", "‏",
    "؜", "⁦", "⁧", "⁨", "⁩", "﻿",
)

# Arabic Presentation Forms-A that appear in body text. U+FDFA (ﷺ) alone occurs
# 3,517 times in Lisan. NFKC would expand it into a multi-word phrase and distort
# token counts, so it is dropped from the match text instead.
PRESENTATION: tuple[str, ...] = (
    tuple(chr(c) for c in range(0xFD3E, 0xFD50))    # ornate parens + ligatures
    # Through U+FDFF inclusive. Stopping at U+FDFD left ﷾ and ﷿ in the index —
    # U+FDFF alone survived into normalized Lisan text 1,639 times.
    + tuple(chr(c) for c in range(0xFDFA, 0xFE00))
)

_DELETE = {ord(c): None for c in TASHKEEL + (TATWEEL,) + INVISIBLE + PRESENTATION + CONTROLS}
_MAP = {ord(k): v for k, v in LETTER_MAP.items()}
_ASCII_FOLD = {c: c + 32 for c in range(ord("A"), ord("Z") + 1)}

_TABLE = {**_DELETE, **_MAP, **_ASCII_FOLD}

# Everything the TS port needs, emitted into the golden fixture for cross-checking.
RULES = {
    "delete": sorted(f"U+{ord(c):04X}" for c in TASHKEEL + (TATWEEL,) + INVISIBLE + PRESENTATION + CONTROLS),
    "map": {f"U+{ord(k):04X}": f"U+{ord(v):04X}" for k, v in LETTER_MAP.items()},
    "ascii_case_fold": True,
    "collapse_whitespace": True,
    # Explicit, because "NFC" alone does not say *when* and the ordering is
    # load-bearing in both directions. See normalize().
    "pipeline": ["NFC", "delete", "map", "ascii_case_fold", "NFC", "collapse_whitespace"],
}


def strip_tashkeel(text: str) -> str:
    """Remove harakat and tatweel only, preserving letter identity."""
    drop = {ord(c): None for c in TASHKEEL + (TATWEEL,)}
    return text.translate(drop)


def normalize(text: str) -> str:
    """Fold `text` to its match form.

    Order is load-bearing and must be mirrored exactly by the TypeScript port:
    **NFC, then translate, then NFC again.**

    The leading NFC composes decomposed sequences (bare alef + combining hamza above)
    into the precomposed characters `LETTER_MAP` is keyed on. Skipping it changes the
    answer for 1,173 sequences — e.g. `U+0648 U+064B U+0654` folds to `ؤ` with NFC
    first and to `و` without it. Both orders agree on the current corpus, but that is
    luck, not a guarantee.

    The trailing NFC makes the function idempotent. Deleting a combining mark can
    leave a base plus a *later* mark that NFC would compose: `a U+0653 U+0301`
    became `a U+0301` and only then `á`, so normalize(normalize(x)) != normalize(x)
    for 220 sequences. None occur in the corpus, but the TS port would diverge.
    """
    if not text:
        return ""
    folded = unicodedata.normalize("NFC", text).translate(_TABLE)
    return " ".join(unicodedata.normalize("NFC", folded).split())


def normalize_root(text: str) -> str:
    """Fold a root to its match form, discarding radical spacing.

    Some dictionaries print roots letter-spaced (`ع س ك ر` in Taj al-Arus) and others
    solid (`عسكر`), sometimes within the same book. Roots are compared despaced.
    """
    return normalize(text).replace(" ", "")


def write_fixture(path: Path) -> dict:
    """Emit the golden fixture consumed by both the Python and TypeScript suites."""
    cases = [
        # (label, input, expected)
        ("empty", "", ""),
        ("plain", "كتب", "كتب"),
        ("tashkeel", "كَتَبَ", "كتب"),
        ("shadda+tashkeel", "الرَّحْمَن", "الرحمن"),
        ("hamza-above", "أَكْتُبُ", "اكتب"),
        ("hamza-below", "إِسْلام", "اسلام"),
        ("madda", "آمَنَ", "امن"),
        ("alef-wasla", "ٱلْحَمْد", "الحمد"),
        ("alef-maqsura", "عَلى", "علي"),
        ("ta-marbuta", "مَكْتَبَة", "مكتبه"),
        ("tatweel", "كــتــب", "كتب"),
        ("superscript-alef", "هَٰذَا", "هذا"),
        ("honorific-fdfa", "النبي ﷺ قال", "النبي قال"),
        ("honorific-fdff", "قال ﷿ ثم", "قال ثم"),
        ("honorific-fdfe", "ذكر ﷾ هنا", "ذكر هنا"),
        ("idempotent-combining", "aٓ́", "á"),
        ("ornate-parens", "﴿محمد﴾", "محمد"),
        ("bidi-marks", "‏كتب‎", "كتب"),
        ("whitespace-collapse", "  كتب   ضرب \n حمد ", "كتب ضرب حمد"),
        ("nul-byte", "كتب\x00ضرب", "كتبضرب"),
        ("c0-controls", "كتب\x01\x1f", "كتب"),
        ("ascii-case", "Lane's LEXICON", "lane's lexicon"),
        ("mixed", "قَالَ ابنُ مَنْظُور ﷺ", "قال ابن منظور"),
        ("nfc-decomposed", "أكتب", "اكتب"),
        ("root-spaced-noop", "ع س ك ر", "ع س ك ر"),
    ]
    root_cases = [
        ("root-solid", "عسكر", "عسكر"),
        ("root-spaced", "ع س ك ر", "عسكر"),
        ("root-spaced-vocalized", "كَ تَ بَ", "كتب"),
        ("root-hamza", "بدأ", "بدا"),
        ("root-maqsura", "رمى", "رمي"),
    ]
    payload = {
        "_comment": (
            "Golden fixture shared by lughat.normalize (Python) and the Expo app's "
            "TypeScript port. Both suites must pass every case. Any divergence is a "
            "silent zero-results bug in offline search."
        ),
        "rules": RULES,
        "normalize": [
            {"label": lbl, "input": src, "expected": want} for lbl, src, want in cases
        ],
        "normalize_root": [
            {"label": lbl, "input": src, "expected": want} for lbl, src, want in root_cases
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


if __name__ == "__main__":
    import sys

    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("tests/fixtures/normalize_vectors.json")
    payload = write_fixture(out)
    bad = [
        c for c in payload["normalize"] if normalize(c["input"]) != c["expected"]
    ] + [
        c for c in payload["normalize_root"] if normalize_root(c["input"]) != c["expected"]
    ]
    if bad:
        for c in bad:
            got = normalize(c["input"]) if c in payload["normalize"] else normalize_root(c["input"])
            print(f"FAIL {c['label']}: {c['input']!r} -> {got!r}, want {c['expected']!r}")
        sys.exit(1)
    print(f"wrote {out} — {len(payload['normalize'])} + {len(payload['normalize_root'])} cases, all passing")
