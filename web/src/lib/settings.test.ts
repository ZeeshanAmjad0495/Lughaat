/**
 * `toggleDictionary` edge cases, every one of which was a reproduced defect.
 *
 * The convention it has to hold up: an EMPTY selection means "all dictionaries".
 * That sentinel is what made the naive implementations wrong — a length comparison
 * cannot distinguish "everything is selected" from "a stale slug is padding the list".
 */
import { describe, expect, it } from "vitest";
import { isDictionaryOn, reconcileDictionaries, toggleDictionary } from "./settings";

const ALL = ["a", "b", "c"];

describe("toggleDictionary", () => {
  it("materialises the implicit all-set before removing one", () => {
    expect(toggleDictionary([], ALL, "b")).toEqual(["a", "c"]);
  });

  it("collapses back to the sentinel when everything ends up selected", () => {
    expect(toggleDictionary(["a", "c"], ALL, "b")).toEqual([]);
  });

  it("never empties the selection", () => {
    // Unpressing the last chip used to reselect everything, leaving that chip
    // reporting aria-pressed=true — the opposite of what the user just did.
    expect(toggleDictionary(["a"], ALL, "a")).toEqual(["a"]);
    expect(isDictionaryOn(toggleDictionary(["a"], ALL, "a"), "a")).toBe(true);
  });

  it("drops slugs that no longer exist instead of wedging every search", () => {
    // A retired slug made the API return 400 forever with no way to recover from
    // the UI, because a length test never noticed it.
    expect(toggleDictionary(["a", "retired"], ALL, "b")).toEqual(["a", "b"]);
    // Every stored slug retired -> treat as "all", so clicking "a" deselects it.
    expect(toggleDictionary(["gone"], ALL, "a")).toEqual(["b", "c"]);
  });

  it("deduplicates", () => {
    expect(toggleDictionary(["a", "a"], ALL, "b")).toEqual(["a", "b"]);
  });

  it("ignores a slug that is not a dictionary", () => {
    expect(toggleDictionary(["a"], ALL, "zzz")).toEqual(["a"]);
  });

  it("is a no-op on a single-dictionary corpus", () => {
    expect(toggleDictionary([], ["only"], "only")).toEqual([]);
    expect(isDictionaryOn(toggleDictionary([], ["only"], "only"), "only")).toBe(true);
  });

  it("handles an empty dictionary list", () => {
    expect(toggleDictionary([], [], "a")).toEqual([]);
  });

  it("reconcile drops retired slugs and is identity when nothing changed", () => {
    const same = ["a", "b"];
    expect(reconcileDictionaries(same, ALL)).toBe(same);
    expect(reconcileDictionaries(["a", "retired"], ALL)).toEqual(["a"]);
    expect(reconcileDictionaries(["gone"], ALL)).toEqual([]);
    expect(reconcileDictionaries([], ALL)).toEqual([]);
  });

  it("round-trips: off then on returns to the sentinel", () => {
    const off = toggleDictionary([], ALL, "b");
    expect(toggleDictionary(off, ALL, "b")).toEqual([]);
  });

  it("every reachable state keeps at least one dictionary on", () => {
    let current: string[] = [];
    for (const slug of [...ALL, ...ALL, ...ALL]) {
      current = toggleDictionary(current, ALL, slug);
      expect(ALL.some((s) => isDictionaryOn(current, s))).toBe(true);
    }
  });
});
