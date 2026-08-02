import { useCallback, useEffect, useState } from "react";
import type { Lang, Mode } from "./api";

export type Theme = "system" | "light" | "dark";

export interface Settings {
  /** Default translation language, per the spec's settings requirement. */
  lang: Lang;
  /** Default dictionary set. Empty means "all". */
  dicts: string[];
  mode: Mode;
  theme: Theme;
}

const KEY = "lughat.settings.v1";

export const DEFAULTS: Settings = { lang: "en", dicts: [], mode: "root", theme: "system" };

function read(): Settings {
  try {
    const raw = localStorage.getItem(KEY);
    if (!raw) return DEFAULTS;
    const parsed = JSON.parse(raw) as Partial<Settings>;
    return {
      lang: parsed.lang === "ur" ? "ur" : "en",
      dicts: Array.isArray(parsed.dicts) ? parsed.dicts.filter((d) => typeof d === "string") : [],
      mode: ["root", "headword", "fulltext"].includes(parsed.mode as string)
        ? (parsed.mode as Mode)
        : "root",
      theme: ["system", "light", "dark"].includes(parsed.theme as string)
        ? (parsed.theme as Theme)
        : "system",
    };
  } catch {
    // Private-browsing or corrupted storage must not take the whole app down.
    return DEFAULTS;
  }
}

/**
 * Toggle one dictionary in a selection where **empty means "all"**.
 *
 * Shared because the settings sheet had its own version that skipped the first step:
 * it never materialised the implicit "all" set, so clicking a chip left that chip's
 * own `aria-pressed` unchanged and silently deselected a *different* dictionary.
 */
export function toggleDictionary(
  current: string[],
  all: string[],
  slug: string,
): string[] {
  if (!all.length || !all.includes(slug)) return current;

  // Reconcile against the live dictionary list first. A slug left behind by a
  // dictionary that no longer exists made EVERY search return 400 permanently, with
  // no way to recover from the UI — the toggle never dropped it because it only ever
  // compared lengths.
  const live = current.filter((s) => all.includes(s));
  // A selection whose every slug has been retired is indistinguishable from no
  // selection at all — and left as-is it renders every chip "off" while searching
  // everything. Fall back to the all-sentinel.
  const set = new Set(live.length ? live : all);

  if (set.has(slug)) {
    // Never empty the selection. Emptying it means "all" here, so unpressing the last
    // chip silently reselected everything and left that chip reading pressed.
    if (set.size === 1) return current.length ? current : [];
    set.delete(slug);
  } else {
    set.add(slug);
  }

  const next = all.filter((s) => set.has(s));      // canonical order, deduplicated
  return next.length === all.length ? [] : next;   // [] is the "all" sentinel
}

/** Whether `slug` is selected, honouring the empty-means-all convention. */
export const isDictionaryOn = (current: string[], slug: string): boolean =>
  current.length === 0 || current.includes(slug);

/** Drop slugs the corpus no longer contains. Returns `current` when nothing changed,
 *  so it is safe to call from an effect without looping. */
export function reconcileDictionaries(current: string[], all: string[]): string[] {
  if (!current.length || !all.length) return current;
  const live = current.filter((s) => all.includes(s));
  if (live.length === current.length) return current;
  return live.length && live.length < all.length ? live : [];
}

export function useSettings() {
  const [settings, setSettings] = useState<Settings>(read);

  useEffect(() => {
    try {
      localStorage.setItem(KEY, JSON.stringify(settings));
    } catch {
      /* storage unavailable; settings stay in memory for this session */
    }
  }, [settings]);

  // The stylesheet keys off data-theme, falling back to prefers-color-scheme when
  // the attribute is absent — so "system" means removing it, not setting a value.
  useEffect(() => {
    const root = document.documentElement;
    if (settings.theme === "system") root.removeAttribute("data-theme");
    else root.setAttribute("data-theme", settings.theme);
  }, [settings.theme]);

  const update = useCallback(
    <K extends keyof Settings>(key: K, value: Settings[K]) =>
      setSettings((s) => ({ ...s, [key]: value })),
    [],
  );

  return { settings, update, setSettings };
}
