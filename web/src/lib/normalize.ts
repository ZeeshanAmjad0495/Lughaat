/**
 * Arabic normalization — the TypeScript half of a cross-language contract.
 *
 * This must produce byte-identical output to `lughat/normalize.py`. If it drifts,
 * offline search on the phone silently disagrees with online search: queries that
 * work against the API return nothing on device, with no error to explain it.
 *
 * `tests/fixtures/normalize_vectors.json` is the shared contract. Both suites run
 * against it — `normalize.test.ts` here, `tests/test_normalize.py` there.
 *
 * Two details are load-bearing and easy to get wrong:
 *
 *  - **Order is NFC, translate, NFC.** The leading NFC composes decomposed sequences
 *    into the precomposed characters the letter map is keyed on. The trailing NFC
 *    makes the function idempotent: deleting a combining mark can leave a base plus a
 *    *later* mark that NFC would then compose.
 *  - **Case folding is ASCII-only.** JavaScript's `toLowerCase()` and Python's
 *    `casefold()` disagree on `ß` and Turkish dotted/dotless i. Restricting to A–Z is
 *    provably identical in both languages, and the corpus needs folding only for
 *    Lane's English.
 */

const range = (lo: number, hi: number): string[] =>
  Array.from({ length: hi - lo + 1 }, (_, i) => String.fromCodePoint(lo + i));

/** Harakat and Quranic marks U+064B..U+065F, plus superscript alef U+0670. */
export const TASHKEEL = [...range(0x064b, 0x065f), "ٰ"];

/** Kashida — a pure display elongation. */
export const TATWEEL = "ـ";

/** Bidi controls and zero-width joiners: invisible, but they split tokens. */
export const INVISIBLE = [
  "​", "‌", "‍", "‎", "‏",
  "؜", "⁦", "⁧", "⁨", "⁩", "﻿",
];

/**
 * C0 controls. NUL matters most: it terminates an FTS5 expression at the C-string
 * level, so the server's closing quote is never seen and SQLite raises.
 */
export const CONTROLS = range(0x00, 0x1f).filter((c) => !"\t\n\r".includes(c));

/**
 * Arabic Presentation Forms-A found in body text — U+FDFA (ﷺ) alone occurs 3,517
 * times in Lisan. NFKC would expand it into a multi-word phrase and distort token
 * counts, so it is dropped from the match text instead.
 */
export const PRESENTATION = [...range(0xfd3e, 0xfd4f), ...range(0xfdfa, 0xfdff)];

export const LETTER_MAP: Record<string, string> = {
  "أ": "ا", // أ -> ا
  "إ": "ا", // إ -> ا
  "آ": "ا", // آ -> ا
  "ٱ": "ا", // ٱ -> ا
  "ى": "ي", // ى -> ي
  "ة": "ه", // ة -> ه
};

const DELETE = new Set([...TASHKEEL, TATWEEL, ...INVISIBLE, ...CONTROLS, ...PRESENTATION]);

/** Remove harakat and tatweel only, preserving letter identity. */
export function stripTashkeel(text: string): string {
  const drop = new Set([...TASHKEEL, TATWEEL]);
  let out = "";
  for (const ch of text) if (!drop.has(ch)) out += ch;
  return out;
}

/** Fold `text` to its match form. Mirrors `lughat.normalize.normalize`. */
export function normalize(text: string): string {
  if (!text) return "";
  let out = "";
  for (const ch of text.normalize("NFC")) {
    if (DELETE.has(ch)) continue;
    const mapped = LETTER_MAP[ch];
    if (mapped !== undefined) {
      out += mapped;
      continue;
    }
    const code = ch.codePointAt(0)!;
    out += code >= 0x41 && code <= 0x5a ? String.fromCodePoint(code + 32) : ch;
  }
  return out.normalize("NFC").split(/\s+/).filter(Boolean).join(" ");
}

/**
 * Fold a root, discarding radical spacing. Some dictionaries print roots
 * letter-spaced (`ع س ك ر`) and others solid, sometimes within one book.
 */
export function normalizeRoot(text: string): string {
  return normalize(text).replace(/ /g, "");
}
