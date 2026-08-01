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
