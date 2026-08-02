/**
 * Design tokens, mirroring the web app so the two clients read as one product.
 *
 * Editorial / manuscript: warm paper rather than white, hairline rules rather than
 * shadows, madder for rubricated headwords. The values are the same hexes the web
 * stylesheet uses, including the contrast-corrected `inkFaint`.
 */

export interface Palette {
  paper: string;
  paperRaised: string;
  paperSunk: string;
  ink: string;
  inkSoft: string;
  inkFaint: string;
  rule: string;
  ruleStrong: string;
  controlBorder: string;
  madder: string;
  madderSoft: string;
  ochre: string;
  focus: string;
  scrim: string;
}

export const LIGHT: Palette = {
  paper: "#fbf7ef",
  paperRaised: "#fffdf8",
  paperSunk: "#f3ece0",
  ink: "#221e1a",
  inkSoft: "#5c5348",
  inkFaint: "#6f6558",      // 5.34:1 on paper — the original #8b8073 failed at 3.62:1
  rule: "#e3dbcb",
  ruleStrong: "#cbc0aa",
  controlBorder: "#96886e", // 3.25:1 — WCAG 1.4.11 for the sole boundary of a control
  madder: "#8c2f1d",
  madderSoft: "#a8543f",
  ochre: "#a67c3d",
  focus: "#2f5d62",
  scrim: "rgba(34,30,26,0.42)",
};

export const DARK: Palette = {
  paper: "#16130f",
  paperRaised: "#1e1a15",
  paperSunk: "#110e0b",
  ink: "#e8e1d4",
  inkSoft: "#a79c8a",
  inkFaint: "#928677",
  rule: "#2e2820",
  ruleStrong: "#443c30",
  controlBorder: "#736958",
  madder: "#d97757",
  madderSoft: "#b9634b",
  ochre: "#c79a55",
  focus: "#6fa8ae",
  scrim: "rgba(0,0,0,0.62)",
};

export const FONTS = {
  arabic: "Amiri",
  arabicBold: "Amiri-Bold",
  urdu: "NotoNastaliqUrdu",
} as const;

export const SPACE = { xs: 4, sm: 8, md: 12, lg: 16, xl: 24, xxl: 32 } as const;

/** Arabic harakat sit above AND below the baseline; 2.05x is what the web app uses. */
export const ENTRY_LINE_HEIGHT = 2.05;
export const ENTRY_FONT_SIZE = 21;

/** Nastaliq is far taller than naskh and needs more room again. */
export const URDU_LINE_HEIGHT = 2.6;
