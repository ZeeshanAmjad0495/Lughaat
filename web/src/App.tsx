import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiError,
  getDictionaries,
  search,
  type Dictionary,
  type Mode,
  type SearchResponse,
} from "./lib/api";
import { useSettings } from "./lib/settings";
import { DictionaryCard } from "./components/DictionaryCard";
import { SettingsSheet } from "./components/SettingsSheet";

const MODES: { id: Mode; ar: string; hint: string }[] = [
  { id: "root", ar: "جذر", hint: "Resolve the word to its root" },
  { id: "headword", ar: "مدخل", hint: "Exact printed headword" },
  { id: "fulltext", ar: "نص", hint: "Anywhere in the entry text" },
];

/** Root override prefix understood by the API — must match `ROOT_PREFIX` server-side. */
const ROOT_PREFIX = "جذر:";

export default function App() {
  const { settings, update } = useSettings();
  const [query, setQuery] = useState("");
  const [result, setResult] = useState<SearchResponse | null>(null);
  const [dictionaries, setDictionaries] = useState<Dictionary[]>([]);
  const [pinnedRoot, setPinnedRoot] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const inFlight = useRef<AbortController | null>(null);

  useEffect(() => {
    const ac = new AbortController();
    getDictionaries(ac.signal)
      .then(setDictionaries)
      .catch(() => {
        /* /health surfaces the real problem; an empty chip row is not fatal */
      });
    return () => ac.abort();
  }, []);

  const active = useMemo(
    () => (settings.dicts.length ? settings.dicts : undefined),
    [settings.dicts],
  );

  const run = useCallback(
    async (q: string, mode: Mode, dicts?: string[]) => {
      inFlight.current?.abort();
      const ac = new AbortController();
      inFlight.current = ac;
      setLoading(true);
      setError(null);
      try {
        setResult(await search({ q, mode, dicts, limit: 50 }, ac.signal));
      } catch (e) {
        if (ac.signal.aborted) return;
        setResult(null);
        setError(
          e instanceof ApiError
            ? e.message
            : "Could not reach the API. Is it running on :8000?",
        );
      } finally {
        if (!ac.signal.aborted) setLoading(false);
      }
    },
    [],
  );

  // Debounced: Arabic input methods emit a lot of intermediate states, and each
  // keystroke would otherwise cancel and restart a request.
  useEffect(() => {
    const q = pinnedRoot ? `${ROOT_PREFIX}${pinnedRoot}` : query.trim();
    if (!q) {
      setResult(null);
      setError(null);
      return;
    }
    const t = setTimeout(() => run(q, settings.mode, active), 220);
    return () => clearTimeout(t);
  }, [query, pinnedRoot, settings.mode, active, run]);

  const onQueryChange = (v: string) => {
    setPinnedRoot(null);
    setQuery(v);
  };

  const showRootChips =
    result && result.mode === "root" && result.roots.length > 1 && !result.explicit_root;

  return (
    <div className="shell">
      <header className="masthead">
        <div className="masthead__top">
          <span className="wordmark" lang="ar">لغات</span>
          <span className="wordmark__latin">Lughat</span>
          <span className="masthead__spacer" />
          <button
            className="iconbtn"
            onClick={() => setShowSettings(true)}
            aria-label="الإعدادات"
            title="Settings"
          >
            {/* Inline so the icon is available offline and inherits currentColor. */}
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6">
              <circle cx="12" cy="12" r="3" />
              <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06A1.65 1.65 0 0 0 15 19.4a1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06A1.65 1.65 0 0 0 4.6 15a1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 4.6a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09A1.65 1.65 0 0 0 15 4.6a1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9c.2.61.78 1 1.42 1H21a2 2 0 1 1 0 4h-.09c-.64 0-1.22.39-1.51 1z" />
            </svg>
          </button>
        </div>

        <div className="search">
          <div className="search__field">
            <input
              className="search__input"
              value={pinnedRoot ? `${ROOT_PREFIX}${pinnedRoot}` : query}
              onChange={(e) => onQueryChange(e.target.value)}
              placeholder="اكتب كلمة عربية…"
              lang="ar"
              dir="rtl"
              autoComplete="off"
              autoCapitalize="off"
              spellCheck={false}
              enterKeyHint="search"
              aria-label="بحث"
            />
            {(query || pinnedRoot) && (
              <button
                className="search__clear"
                onClick={() => { setQuery(""); setPinnedRoot(null); }}
                aria-label="مسح"
              >
                ✕
              </button>
            )}
          </div>
          <div className="modes" role="group" aria-label="نمط البحث">
            {MODES.map((m) => (
              <button
                key={m.id}
                className="modes__btn"
                aria-pressed={settings.mode === m.id}
                onClick={() => update("mode", m.id)}
                title={m.hint}
              >
                {m.ar}
              </button>
            ))}
          </div>
        </div>

        {dictionaries.length > 1 && (
          <div className="chiprow" role="group" aria-label="المعاجم">
            {dictionaries.map((d) => {
              const on = settings.dicts.length === 0 || settings.dicts.includes(d.slug);
              return (
                <button
                  key={d.slug}
                  className="chip"
                  aria-pressed={on}
                  onClick={() => {
                    // An empty set means "all", so the first click has to
                    // materialise the full list before removing one from it.
                    const base = settings.dicts.length
                      ? settings.dicts
                      : dictionaries.map((x) => x.slug);
                    const next = base.includes(d.slug)
                      ? base.filter((s) => s !== d.slug)
                      : [...base, d.slug];
                    update("dicts", next.length === dictionaries.length ? [] : next);
                  }}
                >
                  <span lang="ar">{d.title_ar}</span>
                  {d.died_hijri != null && <span className="chip__year">{d.died_hijri}</span>}
                </button>
              );
            })}
          </div>
        )}
      </header>

      {showRootChips && (
        <>
          <div className="chiplabel">
            الجذور المحتملة — pick one to narrow
          </div>
          <div className="chiprow" role="group" aria-label="الجذور المحتملة">
            {result!.roots.map((r) => (
              <button
                key={r.root}
                className={`chip chip--root${r.attested ? "" : " chip--unattested"}`}
                aria-pressed={pinnedRoot === r.root}
                onClick={() => setPinnedRoot(pinnedRoot === r.root ? null : r.root)}
                title={
                  `${r.source}${r.masked ? " · weak radical expanded" : ""}` +
                  (r.attested ? "" : " · not attested in the corpus")
                }
              >
                <span lang="ar">{r.root}</span>
                <span className="chip__meta">{r.score.toFixed(2)}</span>
              </button>
            ))}
          </div>
        </>
      )}

      <main className="results">
        {loading && !result && (
          <>
            {[0, 1].map((i) => (
              <div className="skeleton" key={i}>
                <div className="skeleton__bar" style={{ width: "40%" }} />
                <div className="skeleton__bar" style={{ width: "92%" }} />
                <div className="skeleton__bar" style={{ width: "78%" }} />
              </div>
            ))}
          </>
        )}

        {error && (
          <p className="note note--error">
            {error}
            <span className="note__hint" style={{ display: "block" }}>
              <code dir="ltr">.venv/bin/uvicorn api.main:app</code>
            </span>
          </p>
        )}

        {!error && result && result.matched === 0 && (
          <div className="note">
            <div className="empty__glyph" lang="ar">؟</div>
            لا نتائج لـ <strong lang="ar">{result.query}</strong>
            <div className="note__hint">
              {result.roots.length
                ? "The roots found are not attested in the loaded dictionaries."
                : `Try جذر: to look a root up directly, or switch to نص for full text.`}
            </div>
          </div>
        )}

        {!error && result && result.matched > 0 && (
          <>
            <div className="resultbar">
              <span className="resultbar__count">
                {result.returned.toLocaleString("ar-EG")}
                {result.truncated && ` من ${result.matched.toLocaleString("ar-EG")}`} نتيجة
              </span>
              {result.explicit_root && <span>جذر محدد يدويًا</span>}
              <span className="masthead__spacer" />
              <span dir="ltr" title={`analyzer: ${result.analyzer}`}>
                {result.normalized}
              </span>
            </div>
            <div className="timeline">
              {result.groups.map((g) => (
                <DictionaryCard key={g.slug} group={g} lang={settings.lang} />
              ))}
            </div>
          </>
        )}

        {!result && !loading && !error && (
          <div className="note">
            <div className="empty__glyph" lang="ar">ﻻ</div>
            اكتب كلمة عربية بأي صيغة — بحركات أو بدونها.
            <div className="note__hint">
              Type an Arabic word in any form. Every dictionary is searched at once and
              shown oldest first.
            </div>
          </div>
        )}
      </main>

      {showSettings && (
        <SettingsSheet
          settings={settings}
          dictionaries={dictionaries}
          onChange={update}
          onClose={() => setShowSettings(false)}
        />
      )}
    </div>
  );
}
