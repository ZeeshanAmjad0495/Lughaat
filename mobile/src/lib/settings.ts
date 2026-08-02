import AsyncStorage from "@react-native-async-storage/async-storage";
import { useCallback, useEffect, useState } from "react";
import { setApiBase, type Lang, type Mode } from "./api";

export type Theme = "system" | "light" | "dark";

export interface Settings {
  lang: Lang;
  dicts: string[];
  mode: Mode;
  theme: Theme;
  /** Overridable because localhost is wrong on a physical device. */
  apiBase: string;
}

const KEY = "lughat.settings.v1";

export const defaults = (apiBase: string): Settings => ({
  lang: "en",
  dicts: [],
  mode: "root",
  theme: "system",
  apiBase,
});

/**
 * Validate every field on the way in.
 *
 * The web client shipped without this and one wrong-shaped value bricked it to a
 * blank page on every load. Storage is untrusted input even when you wrote it.
 */
export function parseSettings(raw: string | null, fallbackApi: string): Settings {
  const base = defaults(fallbackApi);
  if (!raw) return base;
  try {
    const p = JSON.parse(raw) as Partial<Settings>;
    if (!p || typeof p !== "object") return base;
    return {
      lang: p.lang === "ur" ? "ur" : "en",
      dicts: Array.isArray(p.dicts) ? p.dicts.filter((d) => typeof d === "string") : [],
      mode: (["root", "headword", "fulltext"] as const).includes(p.mode as Mode)
        ? (p.mode as Mode)
        : "root",
      theme: (["system", "light", "dark"] as const).includes(p.theme as Theme)
        ? (p.theme as Theme)
        : "system",
      apiBase: typeof p.apiBase === "string" && /^https?:\/\//.test(p.apiBase)
        ? p.apiBase
        : fallbackApi,
    };
  } catch {
    return base;
  }
}

/**
 * Toggle one dictionary where an EMPTY selection means "all".
 *
 * Ported from the web client along with its bug history: a length comparison could not
 * tell "everything selected" from "a retired slug padding the list", so unpressing the
 * last chip silently reselected everything and a stale slug wedged every search at 400.
 */
export function toggleDictionary(current: string[], all: string[], slug: string): string[] {
  if (!all.length || !all.includes(slug)) return current;
  const live = current.filter((s) => all.includes(s));
  const set = new Set(live.length ? live : all);
  if (set.has(slug)) {
    if (set.size === 1) return current.length ? current : [];
    set.delete(slug);
  } else {
    set.add(slug);
  }
  const next = all.filter((s) => set.has(s));
  return next.length === all.length ? [] : next;
}

export const isDictionaryOn = (current: string[], slug: string): boolean =>
  current.length === 0 || current.includes(slug);

export function reconcileDictionaries(current: string[], all: string[]): string[] {
  if (!current.length || !all.length) return current;
  const live = current.filter((s) => all.includes(s));
  if (live.length === current.length) return current;
  return live.length && live.length < all.length ? live : [];
}

export function useSettings(fallbackApi: string) {
  const [settings, setSettings] = useState<Settings>(() => defaults(fallbackApi));
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    let alive = true;
    AsyncStorage.getItem(KEY)
      .then((raw) => {
        if (!alive) return;
        const parsed = parseSettings(raw, fallbackApi);
        setSettings(parsed);
        setApiBase(parsed.apiBase);
      })
      .catch(() => {
        /* storage unavailable; defaults are already in state */
      })
      .finally(() => alive && setLoaded(true));
    return () => {
      alive = false;
    };
  }, [fallbackApi]);

  useEffect(() => {
    if (!loaded) return; // never persist the defaults over a real stored value
    AsyncStorage.setItem(KEY, JSON.stringify(settings)).catch(() => {});
    setApiBase(settings.apiBase);
  }, [settings, loaded]);

  const update = useCallback(
    <K extends keyof Settings>(key: K, value: Settings[K]) =>
      setSettings((s) => ({ ...s, [key]: value })),
    [],
  );

  return { settings, update, setSettings, loaded };
}
