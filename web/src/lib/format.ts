/** Display formatting shared by the shell and the cards. */

/**
 * Arabic-Indic digits.
 *
 * Used for every number the reader sees so a single line never mixes systems — the
 * folio previously read `ج 1 · ص 208` directly above `اعرض كاملًا · ١٬٤٤٢ حرفًا`.
 */
export const ar = (n: number): string => n.toLocaleString("ar-EG");
