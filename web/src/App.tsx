import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiError,
  getDictionaries,
  search,
  type Dictionary,
  type Lang,
  type Mode,
  type SearchResponse,
} from "./lib/api";
import {
  isDictionaryOn,
  reconcileDictionaries,
  toggleDictionary,
  useSettings,
} from "./lib/settings";
import { ar } from "./lib/format";
import { DictionaryCard } from "./components/DictionaryCard";
import { SettingsSheet } from "./components/SettingsSheet";

const MODES: { id: Mode; ar: string; hint: string }[] = [
  { id: "root", ar: "جذر", hint: "Resolve the word to its root" },
  { id: "headword", ar: "مدخل", hint: "Exact printed headword" },
  { id: "fulltext", ar: "نص", hint: "Anywhere in the entry text" },
];

/** Root override prefix understood by the API — must match `ROOT_PREFIX` server-side. */
const ROOT_PREFIX = "جذر:";

/**
 * The last result, kept so the app has something to show offline.
 *
 * The service worker caches `/entry/{id}` for 90 days, but that cache was unreachable:
 * results lived only in component state, so an offline reload rendered an empty page
 * and the cached bodies could never be opened by any user action.
 */
const LAST_RESULT_KEY = "lughat.lastResult.v1";

/** Shape-check a stored result before trusting it.
 *
 * Without this, one valid-JSON-but-wrong-shape value bricked the app: `groups.map is
 * not a function` on every load, and because the crash removed the ✕ button there was
 * no UI left to clear the key. Seven of nine planted payloads reproduced it. A stale
 * schema from an older build is the realistic vector, not a malicious one.
 */
function isSearchResponse(v: unknown): v is SearchResponse {
  if (!v || typeof v !== "object") return false;
  const r = v as Partial<SearchResponse>;
  return (
    typeof r.query === "string" &&
    typeof r.normalized === "string" &&
    Array.isArray(r.roots) &&
    Array.isArray(r.groups) &&
    r.groups.every((g) => g && typeof g === "object" && Array.isArray(g.entries)) &&
    typeof r.matched === "number" &&
    typeof r.returned === "number"
  );
}

function readLastResult(): SearchResponse | null {
  try {
    const raw = localStorage.getItem(LAST_RESULT_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (isSearchResponse(parsed)) return parsed;
    localStorage.removeItem(LAST_RESULT_KEY);   // self-heal rather than crash forever
    return null;
  } catch {
    try {
      localStorage.removeItem(LAST_RESULT_KEY);
    } catch { /* storage unavailable */ }
    return null;
  }
}

/** Latin copy inside the RTL document must be isolated or the bidi algorithm reorders it. */
function Ltr({ children }: { children: React.ReactNode }) {
  return <span className="ltr">{children}</span>;
}

export default function App() {
  const { settings, update, setSettings } = useSettings();
  const [query, setQuery] = useState("");
  const [result, setResult] = useState<SearchResponse | null>(null);
  const [dictionaries, setDictionaries] = useState<Dictionary[]>([]);
  const [pinnedRoot, setPinnedRoot] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [offline, setOffline] = useState(!navigator.onLine);
  const [restored, setRestored] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const inFlight = useRef<AbortController | null>(null);
  const lastRan = useRef<string | null>(null);
  const [retryTick, setRetryTick] = useState(0);
  const settingsButton = useRef<HTMLButtonElement>(null);
  const closeSettings = useCallback(() => setShowSettings(false), []);

  useEffect(() => {
    const on = () => {
      setOffline(false);
      setRetryTick((n) => n + 1);   // nothing else changes, so the effect must be poked
    };
    const off = () => setOffline(true);
    window.addEventListener("online", on);
    window.addEventListener("offline", off);
    return () => {
      window.removeEventListener("online", on);
      window.removeEventListener("offline", off);
    };
  }, []);

  useEffect(() => {
    const ac = new AbortController();
    getDictionaries(ac.signal)
      .then((ds) => {
        setDictionaries(ds);
        // Self-heal a stored selection naming a dictionary that no longer exists —
        // it made every search return 400 with no way to recover from the UI.
        const slugs = ds.map((d) => d.slug);
        setSettings((s) => {
          const next = reconcileDictionaries(s.dicts, slugs);
          return next === s.dicts ? s : { ...s, dicts: next };
        });
      })
      .catch(() => {
        /* an empty chip row is survivable; /health reports the real problem */
      });
    return () => ac.abort();
  }, []);

  // Rehydrate the last search so an offline reload still has something to read.
  //
  // The restored query is recorded in `lastRan` so the debounced effect treats it as
  // already executed. Without that, restoring the query immediately re-fired the
  // search, which fails offline — the feature destroyed its own output ~330ms after
  // painting it.
  useEffect(() => {
    const last = readLastResult();
    if (last) {
      setResult(last);
      const q = last.explicit_root ? "" : last.query;
      lastRan.current = last.explicit_root ? `${ROOT_PREFIX}${last.roots[0]?.root ?? ""}` : q;
      setQuery(q);
      setRestored(true);
    }
  }, []);

  const active = useMemo(
    () => (settings.dicts.length ? settings.dicts : undefined),
    [settings.dicts],
  );

  const run = useCallback(async (q: string, mode: Mode, dicts: string[] | undefined,
                                 prefetch: Lang) => {
    inFlight.current?.abort();
    const ac = new AbortController();
    inFlight.current = ac;
    setLoading(true);
    setError(null);
    setRestored(false);
    try {
      // `prefetch` has the server begin translating the top hits immediately, so
      // pressing Translate usually meets a warm cache rather than a cold generation.
      const data = await search({ q, mode, dicts, limit: 50, prefetch }, ac.signal);
      // The try block had no abort check at all, so a cancelled request still wrote
      // its results, scrolled the page and re-persisted the key.
      if (ac.signal.aborted) return;
      setResult(data);
      // Otherwise a new search renders under a viewport still scrolled into the old
      // one's results, with the root chips above the fold and invisible.
      window.scrollTo({ top: 0, behavior: "auto" });
      try {
        // Validate on the way OUT as well: a server that changes shape would
        // otherwise poison the key for every future load.
        if (isSearchResponse(data)) localStorage.setItem(LAST_RESULT_KEY, JSON.stringify(data));
      } catch {
        /* quota or private browsing; offline rehydration is a bonus, not a requirement */
      }
    } catch (e) {
      if (ac.signal.aborted) return;
      if (e instanceof ApiError) {
        // A reachable server that REFUSED: the previous results are no longer an
        // answer to anything, so clear them and say what the server said.
        setResult(null);
        setError(e.message);
      } else if (!navigator.onLine) {
        // Offline: keep whatever is on screen. Wiping it defeated the entire point of
        // rehydrating a stored result — the offline reload flashed the saved entries
        // and blanked them ~330ms later.
        setOffline(true);
      } else {
        setError("TRANSPORT");
      }
    } finally {
      if (!ac.signal.aborted) setLoading(false);
    }
  }, []);

  // Debounced: Arabic input methods emit many intermediate states, and each keystroke
  // would otherwise cancel and restart a request.
  useEffect(() => {
    const q = pinnedRoot ? `${ROOT_PREFIX}${pinnedRoot}` : query.trim();
    if (!q) {
      inFlight.current?.abort();
      inFlight.current = null;
      setLoading(false);
      setError(null);
      return;
    }
    if (lastRan.current === q && !retryTick) return;
    const t = setTimeout(() => {
      lastRan.current = q;
      run(q, settings.mode, active, settings.lang);
    }, 220);
    return () => clearTimeout(t);
  }, [query, pinnedRoot, settings.mode, settings.lang, active, run, retryTick]);

  const onQueryChange = (v: string) => {
    setPinnedRoot(null);
    setQuery(v);
  };

  const clearAll = () => {
    setQuery("");
    setPinnedRoot(null);
    setResult(null);
    setError(null);
    try {
      localStorage.removeItem(LAST_RESULT_KEY);
    } catch {
      /* nothing to clean up */
    }
  };

  const showRootChips =
    result && result.mode === "root" && result.roots.length > 1 && !result.explicit_root;

  // Announced to assistive technology. The search fires itself 220ms after typing with
  // no submit event, so without this a screen-reader user gets no signal at all.
  const statusLine = loading
    ? "جارٍ البحث"
    : error
      ? "تعذر البحث"
      : result
        ? result.matched === 0
          ? `لا نتائج لـ ${result.query}`
          : `${result.returned} نتيجة من ${result.matched}`
        : "";

  return (
    <div className="shell">
      <a className="skip" href="#results">تخطَّ إلى النتائج</a>

      <header className="masthead">
        <div className="masthead__top">
          <h1 className="wordmark" lang="ar">لغات</h1>
          <span className="wordmark__latin">Lughat</span>
          <span className="masthead__spacer" />
          <button
            className="iconbtn"
            ref={settingsButton}
            onClick={() => setShowSettings(true)}
            aria-label="الإعدادات"
            aria-haspopup="dialog"
            aria-expanded={showSettings}
          >
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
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
              <button className="search__clear" onClick={clearAll} aria-label="مسح">✕</button>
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
                aria-label={`${m.ar} — ${m.hint}`}
              >
                <span aria-hidden="true">{m.ar}</span>
              </button>
            ))}
          </div>
        </div>

        {dictionaries.length > 1 && (
          <div className="chiprow" role="group" aria-label="المعاجم">
            {dictionaries.map((d) => (
              <button
                key={d.slug}
                className="chip"
                aria-pressed={isDictionaryOn(settings.dicts, d.slug)}
                onClick={() =>
                  update(
                    "dicts",
                    toggleDictionary(
                      settings.dicts,
                      dictionaries.map((x) => x.slug),
                      d.slug,
                    ),
                  )
                }
              >
                <span lang="ar">{d.title_ar}</span>
                {d.died_hijri != null && <span className="chip__year">{ar(d.died_hijri)}</span>}
              </button>
            ))}
          </div>
        )}

        {/* Inside the masthead: this is the primary disambiguation control, and outside
            it scrolled away under a 193px sticky header while still being the thing the
            reader needs to act on. */}
        {showRootChips && (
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
        )}
      </header>

      <p className="sr-only" role="status" aria-live="polite" aria-atomic="true">
        {statusLine}
      </p>

      <main className="results" id="results" aria-busy={loading}>
        {offline && (
          <p className="banner" role="status">
            أنت غير متصل —{" "}
            <Ltr>offline. Entries you have already opened stay readable.</Ltr>
          </p>
        )}

        {loading && (
          <>
            {[0, 1].map((i) => (
              <div className="skeleton" key={i} aria-hidden="true">
                <div className="skeleton__bar" style={{ width: "40%" }} />
                <div className="skeleton__bar" style={{ width: "92%" }} />
                <div className="skeleton__bar" style={{ width: "78%" }} />
              </div>
            ))}
          </>
        )}

        {!loading && error && (
          <p className="note note--error" role="alert">
            {error === "TRANSPORT" ? (
              <>
                تعذر الوصول إلى الخادم.
                {import.meta.env.DEV && (
                  <span className="note__hint" style={{ display: "block" }}>
                    <code className="ltr">.venv/bin/uvicorn api.main:app</code>
                  </span>
                )}
              </>
            ) : (
              <Ltr>{error}</Ltr>
            )}
          </p>
        )}

        {!loading && !error && result && result.matched === 0 && (
          <div className="note">
            <div className="empty__glyph" lang="ar" aria-hidden="true">؟</div>
            لا نتائج لـ <strong lang="ar">{result.query}</strong>
            <div className="note__hint">
              {result.roots.length ? (
                <Ltr>The roots found are not attested in the loaded dictionaries.</Ltr>
              ) : (
                <>
                  جرّب <bdi lang="ar">جذر:</bdi> للبحث عن جذر مباشرة، أو انتقل إلى{" "}
                  <bdi lang="ar">نص</bdi> للبحث في المتن.
                </>
              )}
            </div>
          </div>
        )}

        {!loading && !error && result && result.matched > 0 && (
          <>
            <div className="resultbar">
              <span className="resultbar__count">
                {ar(result.returned)}
                {result.truncated && ` من ${ar(result.matched)}`} نتيجة
              </span>
              {result.explicit_root && <span>جذر محدد يدويًا</span>}
              {restored && <span>محفوظ</span>}
              <span className="masthead__spacer" />
              <span lang="ar" title={`analyzer: ${result.analyzer}`}>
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
            <div className="empty__glyph" lang="ar" aria-hidden="true">ﻻ</div>
            اكتب كلمة عربية بأي صيغة — بحركات أو بدونها.
            <div className="note__hint">
              <Ltr>
                Type an Arabic word in any form. Every dictionary is searched at once and
                shown oldest first.
              </Ltr>
            </div>
          </div>
        )}
      </main>

      {showSettings && (
        <SettingsSheet
          settings={settings}
          dictionaries={dictionaries}
          onChange={update}
          onClose={closeSettings}
          returnFocusTo={settingsButton}
        />
      )}
    </div>
  );
}
