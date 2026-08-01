import { useCallback, useState } from "react";
import {
  ApiError,
  getEntry,
  translate,
  type DictionaryGroup,
  type EntryHit,
  type Lang,
} from "../lib/api";

/** Bodies longer than this open collapsed. Lisan's كتب article is 11,820 characters. */
const COLLAPSE_OVER = 700;

function Folio({ entry }: { entry: EntryHit }) {
  const parts: string[] = [];
  if (entry.vol) parts.push(`ج ${entry.vol}`);
  if (entry.page != null) parts.push(`ص ${entry.page}`);
  // The printed page can be null in the source; the logical page never is, and it is
  // what actually identifies the location.
  if (!parts.length) parts.push(`§${entry.logical_page}`);
  return <span className="entry__folio">{parts.join(" · ")}</span>;
}

function Entry({ entry, lang }: { entry: EntryHit; lang: Lang }) {
  const [full, setFull] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [translation, setTranslation] = useState<string | null>(null);
  const [translating, setTranslating] = useState(false);

  const long = entry.body_chars > COLLAPSE_OVER;
  const text = open && full ? full : entry.preview;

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
    try {
      const res = await translate(entry.id, lang);
      setTranslation(res.text);
    } catch (e) {
      setError(
        e instanceof ApiError && e.status === 404
          ? "Translation arrives in Phase 4 — the endpoint is not built yet."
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
        className={`entry__body${long && !open ? " entry__body--clipped" : ""}`}
        lang="ar"
        dir="rtl"
      >
        {text}
      </div>

      <div className="entry__actions">
        {long && (
          <button className="action" onClick={toggle} disabled={busy} aria-expanded={open}>
            {busy
              ? "…"
              : open
                ? "اطوِ"
                : `اعرض كاملًا · ${entry.body_chars.toLocaleString("ar-EG")} حرفًا`}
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

      {error && <p className="note note--error note__hint">{error}</p>}

      {translation && (
        <div className="translation">
          <div className="translation__label">
            {lang === "en" ? "English" : "اردو"}
          </div>
          <div className="translation__text" lang={lang} dir={lang === "en" ? "ltr" : "rtl"}>
            {translation}
          </div>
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
            <span className="card__died">ت {group.died_hijri} هـ</span>
          )}
          <span dir="ltr">{group.title_en}</span>
          {group.truncated && (
            <span title={`${group.matched} matching entries in this dictionary`}>
              · عرض {group.entries.length} من {group.matched}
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
