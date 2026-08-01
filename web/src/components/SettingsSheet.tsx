import { useCallback, useEffect, useRef } from "react";
import type { Dictionary } from "../lib/api";
import { isDictionaryOn, toggleDictionary, type Settings, type Theme } from "../lib/settings";

interface Props {
  settings: Settings;
  dictionaries: Dictionary[];
  onChange: <K extends keyof Settings>(key: K, value: Settings[K]) => void;
  onClose: () => void;
  /** Focus returns here on close, per WCAG 2.4.3. */
  returnFocusTo?: React.RefObject<HTMLElement>;
}

const FOCUSABLE =
  'button:not([disabled]), [href], input:not([disabled]), select, textarea, [tabindex]:not([tabindex="-1"])';

export function SettingsSheet({
  settings,
  dictionaries,
  onChange,
  onClose,
  returnFocusTo,
}: Props) {
  const panel = useRef<HTMLDivElement>(null);

  const tabbables = useCallback(
    () => Array.from(panel.current?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? []),
    [],
  );

  useEffect(() => {
    // Whatever had focus before, so it can be handed back. Captured rather than
    // assumed: the sheet can be opened by keyboard from anywhere.
    const previous = (returnFocusTo?.current ?? document.activeElement) as HTMLElement | null;

    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        onClose();
        return;
      }
      if (e.key !== "Tab") return;

      // aria-modal="true" is a promise to assistive tech that the rest of the page is
      // unavailable. Without a trap it is a lie: Tab walked straight out into the
      // masthead behind the scrim.
      const items = tabbables();
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      const active = document.activeElement as HTMLElement | null;

      if (e.shiftKey && (active === first || !panel.current?.contains(active))) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && active === last) {
        e.preventDefault();
        first.focus();
      }
    };

    document.addEventListener("keydown", onKey);
    tabbables()[0]?.focus();

    return () => {
      document.removeEventListener("keydown", onKey);
      previous?.focus?.();
    };
  }, [onClose, returnFocusTo, tabbables]);

  const slugs = dictionaries.map((d) => d.slug);

  return (
    <div className="sheet" onClick={onClose} role="presentation">
      <div
        className="sheet__panel"
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-label="الإعدادات"
        onClick={(e) => e.stopPropagation()}
      >
        <h2 className="sheet__title">الإعدادات</h2>

        <div className="field">
          <label className="field__label">
            لغة الترجمة · <span className="ltr">Translation language</span>
          </label>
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
          <label className="field__label">
            المعاجم الافتراضية · <span className="ltr">Default dictionaries</span>
          </label>
          <div className="chiprow" style={{ flexWrap: "wrap", overflow: "visible" }}>
            {dictionaries.map((d) => (
              <button
                key={d.slug}
                className="chip"
                aria-pressed={isDictionaryOn(settings.dicts, d.slug)}
                // Shared with the header chips. The local version here skipped
                // materialising the implicit "all" set, so a click left this chip's own
                // pressed state unchanged and silently deselected a different one.
                onClick={() =>
                  onChange("dicts", toggleDictionary(settings.dicts, slugs, d.slug))
                }
              >
                <span lang="ar">{d.title_ar}</span>
                {d.died_hijri != null && <span className="chip__year">{d.died_hijri}</span>}
              </button>
            ))}
          </div>
          <p className="field__hint">
            اختيار لا شيء يعني الكل —{" "}
            <span className="ltr">deselecting everything searches all dictionaries.</span>
          </p>
        </div>

        <div className="field">
          <label className="field__label">
            المظهر · <span className="ltr">Appearance</span>
          </label>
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
          تم · <span className="ltr">Done</span>
        </button>
      </div>
    </div>
  );
}
