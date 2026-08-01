/**
 * Cross-language parity: this suite consumes the SAME fixture as the Python tests.
 * A failure here means offline search on the phone will disagree with the API.
 */
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { normalize, normalizeRoot } from "./normalize";

type Case = { label: string; input: string; expected: string };
const fixture = JSON.parse(
  readFileSync(resolve(__dirname, "../../../tests/fixtures/normalize_vectors.json"), "utf8"),
) as { normalize: Case[]; normalize_root: Case[] };

describe("normalize — shared golden fixture", () => {
  it("fixture is present and non-trivial", () => {
    expect(fixture.normalize.length).toBeGreaterThanOrEqual(15);
    expect(fixture.normalize_root.length).toBeGreaterThanOrEqual(4);
  });

  for (const c of fixture.normalize) {
    it(`normalize: ${c.label}`, () => expect(normalize(c.input)).toBe(c.expected));
  }
  for (const c of fixture.normalize_root) {
    it(`normalizeRoot: ${c.label}`, () => expect(normalizeRoot(c.input)).toBe(c.expected));
  }
});

describe("normalize — properties", () => {
  it("is idempotent", () => {
    for (const s of ["كَتَبَ", "مَكْتَبَة", "ٱلْحَمْد", "النبي ﷺ", "Lane's LEXICON", "aٓ́"]) {
      expect(normalize(normalize(s))).toBe(normalize(s));
    }
  });
  it("collapses every hamza variant", () => {
    const forms = ["أكتب", "إكتب", "آكتب", "ٱكتب", "اكتب"];
    expect(new Set(forms.map(normalize)).size).toBe(1);
  });
  it("case folding never leaves ASCII uppercase", () => {
    expect(normalize("ABCXYZ")).toBe("abcxyz");
  });
});
