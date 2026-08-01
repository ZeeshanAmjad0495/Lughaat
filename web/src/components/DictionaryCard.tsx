import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import {
  ApiError,
  getEntry,
  translate,
  type DictionaryGroup,
  type EntryHit,
  type Lang,
} from "../lib/api";
import { ar } from "../lib/format";

/** Bodies longer than this open collapsed. Lisan's كتب article is 11,820 characters. */
const COLLAPSE_OVER = 700;

function Folio({ entry }: { entry: EntryHit }) {
  const parts: string[] = [];
  if (entry.vol) parts.push(`ج ${ar(Number(entry.vol))}`);
  if (entry.page != null) parts.push(`ص ${ar(entry.page)}`);
  // The printed page can be null in the source; the logical page never is, and it is
  // what actually identifies the location.
  if (!parts.length) parts.push(`§${ar(entry.logical_page)}`);
  return <span className="entry__folio">{parts.join(" · ")}</span>;
}

function Entry({ entry, lang }: { entry: EntryHit; lang: Lang }) {
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);
  const [full, setFull] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [translation, setTranslation] = useState<string | null>(null);
  const [translating, setTranslating] = useState(false);
  const [cached, setCached] = useState(false);

  const bodyId = useId();
  const bodyRef = useRef<HTMLDivElement>(null);
  const [overflows, setOverflows] = useState(false);

  const long = entry.body_chars > COLLAPSE_OVER;
  const text = open && full ? full : entry.preview;

  // Measure rather than infer. body_chars counts the WHOLE article, but search returns
  // only a 320-character preview, so an 11,820-char entry often renders a preview that
  // fits well inside the 248px cap — and still got masked, fading its last legible line
  // to nothing with no content beneath it.
  useLayoutEffect(() => {
    const el = bodyRef.current;
    if (!el) return;
    const measure = () => setOverflows(el.scrollHeight > el.clientHeight + 1);
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [text, open]);

  const toggle = useCallback(async () => {
    if (open) {
      setOpen(false);
      return;
    }
    if (full) {
      setOpen(true);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      // Search returns a 320-character preview; the whole article needs a fetch.
      const data = await getEntry(entry.id);
      setFull(data.body);
      setOpen(true);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "could not load the full entry");
    } finally {
      setBusy(false);
    }
  }, [open, full, entry.id]);

  const onTranslate = useCallback(async () => {
    setTranslating(true);
    setError(null);
    setTranslation("");
    setCached(false);
    try {
      await translate(entry.id, lang, (e) => {
        switch (e.type) {
          case "cached":
            setTranslation(e.text);
            setCached(true);
            break;
          case "delta":
            // Append rather than replace: the provider can take the better part of a
            // minute before its first token, so this is the whole point of streaming.
            setTranslation((prev) => (prev ?? "") + e.text);
            break;
          case "warning":
            setError(e.message);
            break;
          case "error":
            setError(e.message);
            break;
          case "done":
            setTranslating(false);
            break;
        }
      });
    } catch (e) {
      setError(
        e instanceof ApiError && e.status === 404
          ? "This entry no longer exists."
          : e instanceof Error
            ? e.message
            : "translation failed",
      );
    } finally {
      setTranslating(false);
    }
  }, [entry.id, lang]);

  return (
    <article className="entry">
      <header className="entry__head">
        <span className="entry__headword" lang="ar">{entry.headword}</span>
        {entry.breadcrumb && (
          <span className="entry__crumb" lang="ar">{entry.breadcrumb}</span>
        )}
        <Folio entry={entry} />
      </header>

      <div
        ref={bodyRef}
        id={bodyId}
        className={`entry__body${!open ? " entry__body--capped" : ""}${
          !open && overflows ? " entry__body--clipped" : ""
        }`}
        lang="ar"
        dir="rtl"
      >
        {text}
      </div>

      <div className="entry__actions">
        {(long || overflows) && (
          <button
            className="action"
            onClick={toggle}
            disabled={busy}
            aria-expanded={open}
            aria-controls={bodyId}
          >
            {busy
              ? "…"
              : open
                ? "اطوِ"
                : `اعرض كاملًا · ${ar(entry.body_chars)} حرفًا`}
          </button>
        )}
        <button
          className="action action--primary"
          onClick={onTranslate}
          disabled={translating}
        >
          {translating ? "…" : lang === "ur" ? "ترجمہ" : "Translate"}
        </button>
      </div>

      {error && (
        <p className="note note--error note__hint ltr" role="alert">{error}</p>
      )}

      {(translation || translating) && (
        <div className="translation">
          <div className="translation__label">
            {lang === "en" ? "English" : "اردو"}
            {cached && <span className="translation__badge">محفوظ · cached</span>}
            {translating && <span className="translation__badge">…</span>}
          </div>
          <div className="translation__text" lang={lang} dir={lang === "en" ? "ltr" : "rtl"}>
            {translation}
            {translating && <span className="caret" aria-hidden="true" />}
          </div>
          {translating && !translation && (
            <p className="field__hint">
              الترجمة قيد الإنشاء… first tokens can take up to a minute.
            </p>
          )}
        </div>
      )}
    </article>
  );
}

export function DictionaryCard({ group, lang }: { group: DictionaryGroup; lang: Lang }) {
  return (
    <section className="card">
      <header className="card__head">
        <h2 className="card__title" lang="ar">{group.title_ar}</h2>
        <div className="card__byline">
          <span className="card__author" lang="ar">{group.author}</span>
          {group.died_hijri != null && (
            <span className="card__died">ت {ar(group.died_hijri)} هـ</span>
          )}
          <span dir="ltr">{group.title_en}</span>
          {group.truncated && (
            <span title={`${group.matched} matching entries in this dictionary`}>
              · عرض {ar(group.entries.length)} من {ar(group.matched)}
            </span>
          )}
        </div>
      </header>

      {group.entries.map((e) => (
        <Entry key={e.id} entry={e} lang={lang} />
      ))}
    </section>
  );
}
