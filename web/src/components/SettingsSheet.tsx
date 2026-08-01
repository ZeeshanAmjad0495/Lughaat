import { useEffect, useRef } from "react";
import type { Dictionary } from "../lib/api";
import type { Settings, Theme } from "../lib/settings";

interface Props {
  settings: Settings;
  dictionaries: Dictionary[];
  onChange: <K extends keyof Settings>(key: K, value: Settings[K]) => void;
  onClose: () => void;
}

export function SettingsSheet({ settings, dictionaries, onChange, onClose }: Props) {
  const panel = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    document.addEventListener("keydown", onKey);
    panel.current?.focus();
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  const toggleDict = (slug: string) => {
    const next = settings.dicts.includes(slug)
      ? settings.dicts.filter((s) => s !== slug)
      : [...settings.dicts, slug];
    onChange("dicts", next);
  };

  return (
    <div className="sheet" onClick={onClose} role="presentation">
      <div
        className="sheet__panel"
        ref={panel}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-label="الإعدادات"
        onClick={(e) => e.stopPropagation()}
      >
        <h2 className="sheet__title">الإعدادات</h2>

        <div className="field">
          <label className="field__label">لغة الترجمة · Translation language</label>
          <div className="segmented">
            {(["en", "ur"] as const).map((l) => (
              <button
                key={l}
                aria-pressed={settings.lang === l}
                onClick={() => onChange("lang", l)}
              >
                {l === "en" ? "English" : "اردو"}
              </button>
            ))}
          </div>
        </div>

        <div className="field">
          <label className="field__label">المعاجم الافتراضية · Default dictionaries</label>
          <div className="chiprow" style={{ flexWrap: "wrap", overflow: "visible" }}>
            {dictionaries.map((d) => (
              <button
                key={d.slug}
                className="chip"
                aria-pressed={settings.dicts.length === 0 || settings.dicts.includes(d.slug)}
                onClick={() => toggleDict(d.slug)}
              >
                <span lang="ar">{d.title_ar}</span>
                {d.died_hijri != null && <span className="chip__year">{d.died_hijri}</span>}
              </button>
            ))}
          </div>
          <p className="field__hint">
            اختيار لا شيء يعني الكل — deselecting everything searches all dictionaries.
          </p>
        </div>

        <div className="field">
          <label className="field__label">المظهر · Appearance</label>
          <div className="segmented">
            {(["system", "light", "dark"] as Theme[]).map((t) => (
              <button
                key={t}
                aria-pressed={settings.theme === t}
                onClick={() => onChange("theme", t)}
              >
                {t === "system" ? "تلقائي" : t === "light" ? "فاتح" : "داكن"}
              </button>
            ))}
          </div>
        </div>

        <button className="action" onClick={onClose} style={{ width: "100%" }}>
          تم · Done
        </button>
      </div>
    </div>
  );
}
