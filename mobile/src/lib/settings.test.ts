/**
 * Pure-logic tests for the native client.
 *
 * The dictionary-toggle rules are ported from the web client along with the defects
 * they were written to prevent, so the same cases are asserted here — a port is
 * exactly where a fixed bug quietly comes back.
 */
import { describe, expect, it, vi } from "vitest";

vi.mock("@react-native-async-storage/async-storage", () => ({
  default: { getItem: vi.fn(), setItem: vi.fn() },
}));
vi.mock("expo-constants", () => ({ default: { expoConfig: null, expoGoConfig: null } }));
vi.mock("expo/fetch", () => ({ fetch: vi.fn() }));

const { isDictionaryOn, parseSettings, reconcileDictionaries, toggleDictionary } =
  await import("./settings");

const ALL = ["a", "b", "c"];

describe("toggleDictionary", () => {
  it("materialises the implicit all-set before removing one", () => {
    expect(toggleDictionary([], ALL, "b")).toEqual(["a", "c"]);
  });

  it("collapses back to the sentinel when everything is selected again", () => {
    expect(toggleDictionary(["a", "c"], ALL, "b")).toEqual([]);
  });

  it("never empties the selection", () => {
    expect(toggleDictionary(["a"], ALL, "a")).toEqual(["a"]);
    expect(isDictionaryOn(toggleDictionary(["a"], ALL, "a"), "a")).toBe(true);
  });

  it("drops retired slugs rather than wedging every search at 400", () => {
    expect(toggleDictionary(["a", "retired"], ALL, "b")).toEqual(["a", "b"]);
    expect(toggleDictionary(["gone"], ALL, "a")).toEqual(["b", "c"]);
  });

  it("deduplicates and ignores unknown slugs", () => {
    expect(toggleDictionary(["a", "a"], ALL, "b")).toEqual(["a", "b"]);
    expect(toggleDictionary(["a"], ALL, "zzz")).toEqual(["a"]);
  });

  it("is a no-op on a single-dictionary corpus", () => {
    expect(toggleDictionary([], ["only"], "only")).toEqual([]);
  });

  it("keeps at least one dictionary on through any sequence", () => {
    let cur: string[] = [];
    for (const slug of [...ALL, ...ALL, ...ALL]) {
      cur = toggleDictionary(cur, ALL, slug);
      expect(ALL.some((s) => isDictionaryOn(cur, s))).toBe(true);
    }
  });
});

describe("reconcileDictionaries", () => {
  it("is identity when nothing changed", () => {
    const same = ["a", "b"];
    expect(reconcileDictionaries(same, ALL)).toBe(same);
  });
  it("drops slugs the corpus no longer has", () => {
    expect(reconcileDictionaries(["a", "retired"], ALL)).toEqual(["a"]);
    expect(reconcileDictionaries(["gone"], ALL)).toEqual([]);
  });
});

describe("parseSettings", () => {
  const API = "http://127.0.0.1:8000";

  it("returns defaults for absent or unparseable storage", () => {
    expect(parseSettings(null, API).lang).toBe("en");
    expect(parseSettings("{not json", API).mode).toBe("root");
  });

  it("rejects wrong-shaped values instead of crashing", () => {
    // The web client shipped without this and one bad value bricked it to a blank page.
    for (const bad of ["42", '"hello"', "[1,2,3]", "null"]) {
      expect(parseSettings(bad, API).apiBase).toBe(API);
    }
  });

  it("rejects unknown enum members", () => {
    const s = parseSettings(JSON.stringify({ lang: "fr", mode: "sideways", theme: "neon" }), API);
    expect([s.lang, s.mode, s.theme]).toEqual(["en", "root", "system"]);
  });

  it("filters non-strings out of dicts", () => {
    expect(parseSettings(JSON.stringify({ dicts: ["a", 7, null] }), API).dicts).toEqual(["a"]);
  });

  it("only accepts an http(s) API base", () => {
    expect(parseSettings(JSON.stringify({ apiBase: "notaurl" }), API).apiBase).toBe(API);
    expect(parseSettings(JSON.stringify({ apiBase: "http://10.0.0.2:8000" }), API).apiBase)
      .toBe("http://10.0.0.2:8000");
  });
});
