/**
 * Wrap a run in FIRST STRONG ISOLATE … POP DIRECTIONAL ISOLATE.
 *
 * `writingDirection` is a no-op on Android in RN 0.86 — the value is serialised, but
 * `TextAttributeProps.kt` maps `TA_KEY_BEST_WRITING_DIRECTION` to an empty branch — so
 * a Latin run inside Arabic prose keeps its base direction on iOS and loses it on
 * Android, where trailing punctuation reorders to the start of the line. The isolate
 * characters are handled by the Unicode bidi algorithm itself and so work on both.
 */
export const isolate = (s: string) => `⁨${s}⁩`;

/** Arabic-Indic digits, so a line never mixes numeral systems. */
export const ar = (n: number) => n.toLocaleString("ar-EG");

/** Root scores, at the two decimals the ranking actually distinguishes. */
export const arScore = (n: number) =>
  n.toLocaleString("ar-EG", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
