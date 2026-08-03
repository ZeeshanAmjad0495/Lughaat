/** Typed client for the Lughat API. Mirrors `lughat/search.py`'s response shapes. */

export type Mode = "root" | "headword" | "fulltext";
export type Lang = "en" | "ur";

export interface RootCandidate {
  root: string;
  score: number;
  /** `camel` / `corpus` / `literal` / `stripped`, or a `+`-joined union of them. */
  source: string;
  /** Expanded from a CALIMA `#` weak radical, so speculative. */
  masked: boolean;
  /** Present in at least one dictionary. Unattested roots cannot return entries. */
  attested: boolean;
}

export interface EntryHit {
  id: number;
  root: string;
  headword: string;
  vol: string | null;
  page: number | null;
  logical_page: number;
  breadcrumb: string | null;
  preview: string;
  body_chars: number;
}

export interface DictionaryGroup {
  slug: string;
  title_ar: string;
  title_en: string;
  author: string;
  died_hijri: number | null;
  /** Rows matching in this dictionary — may exceed `entries.length`. */
  matched: number;
  truncated: boolean;
  entries: EntryHit[];
}

export interface SearchResponse {
  query: string;
  normalized: string;
  mode: Mode;
  explicit_root: boolean;
  analyzer: string;
  roots: RootCandidate[];
  /** Rows in this payload. */
  returned: number;
  /** Rows that exist. Deliberately distinct from `returned`. */
  matched: number;
  truncated: boolean;
  limit: number;
  offset: number;
  groups: DictionaryGroup[];
}

export interface Dictionary {
  slug: string;
  title_ar: string;
  title_en: string;
  author: string;
  died_hijri: number | null;
  language: string;
  book_id: number | null;
  entries: number;
}

export interface FullEntry extends Omit<EntryHit, "preview" | "body_chars"> {
  body: string;
  /** The printed edition's editorial apparatus for this page — not the lexicon text. */
  page_notes: string | null;
  slug: string;
  title_ar: string;
  title_en: string;
  author: string;
  died_hijri: number | null;
}

export class ApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
    this.name = "ApiError";
  }
}

async function get<T>(path: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(path, { signal, headers: { accept: "application/json" } });
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (body?.detail) detail = typeof body.detail === "string" ? body.detail : detail;
    } catch {
      /* non-JSON error body; keep the status line */
    }
    throw new ApiError(res.status, detail);
  }
  return res.json() as Promise<T>;
}

export function search(
  params: { q: string; mode?: Mode; dicts?: string[]; limit?: number; offset?: number;
            prefetch?: Lang },
  signal?: AbortSignal,
): Promise<SearchResponse> {
  const qs = new URLSearchParams({ q: params.q });
  if (params.mode) qs.set("mode", params.mode);
  if (params.dicts?.length) qs.set("dicts", params.dicts.join(","));
  if (params.limit) qs.set("limit", String(params.limit));
  if (params.offset) qs.set("offset", String(params.offset));
  // Ask the server to start translating the top hits now rather than when the
  // reader presses Translate, which is otherwise a cold wait every time.
  if (params.prefetch) qs.set("prefetch", params.prefetch);
  return get<SearchResponse>(`/search?${qs}`, signal);
}

export const getDictionaries = (signal?: AbortSignal) =>
  get<Dictionary[]>("/dictionaries", signal);

export const getEntry = (id: number, signal?: AbortSignal) =>
  get<FullEntry>(`/entry/${id}`, signal);

export type TranslateEvent =
  | { type: "start"; lang: Lang; model: string; source_chars: number }
  | { type: "cached"; lang: Lang; text: string; model: string; created_at: string }
  | { type: "delta"; text: string }
  | { type: "warning"; message: string }
  | { type: "error"; message: string }
  // `complete` is false when the provider stopped before the end of the entry.
  // Rendering that as finished prose is how a truncated article looked authoritative.
  | { type: "done"; cached: boolean; chars: number; complete?: boolean; model?: string };

/**
 * Stream a translation, calling `onEvent` for each server-sent event.
 *
 * Entries run to tens of thousands of characters and the provider can take the better
 * part of a minute before its first token, so the reader watches prose arrive rather
 * than a spinner. A cached translation arrives as a single `cached` event instead.
 *
 * Parsed by hand rather than with EventSource, which only does GET and cannot be
 * aborted cleanly.
 */
export async function translate(
  id: number,
  lang: Lang,
  onEvent: (e: TranslateEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(`/entry/${id}/translate?lang=${lang}`, {
    method: "POST",
    headers: { accept: "text/event-stream" },
    signal,
  });
  if (!res.ok || !res.body) {
    throw new ApiError(res.status, `translation unavailable (${res.status})`);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    // Events are separated by a blank line; a chunk boundary can land mid-event,
    // so anything after the last separator stays buffered.
    const parts = buffer.split("\n\n");
    buffer = parts.pop() ?? "";
    for (const part of parts) {
      for (const line of part.split("\n")) {
        if (!line.startsWith("data:")) continue;
        try {
          onEvent(JSON.parse(line.slice(5).trim()) as TranslateEvent);
        } catch {
          /* a malformed event must not abort a translation already in progress */
        }
      }
    }
  }
}
