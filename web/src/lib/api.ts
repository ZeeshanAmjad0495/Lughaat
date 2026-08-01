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
  params: { q: string; mode?: Mode; dicts?: string[]; limit?: number; offset?: number },
  signal?: AbortSignal,
): Promise<SearchResponse> {
  const qs = new URLSearchParams({ q: params.q });
  if (params.mode) qs.set("mode", params.mode);
  if (params.dicts?.length) qs.set("dicts", params.dicts.join(","));
  if (params.limit) qs.set("limit", String(params.limit));
  if (params.offset) qs.set("offset", String(params.offset));
  return get<SearchResponse>(`/search?${qs}`, signal);
}

export const getDictionaries = (signal?: AbortSignal) =>
  get<Dictionary[]>("/dictionaries", signal);

export const getEntry = (id: number, signal?: AbortSignal) =>
  get<FullEntry>(`/entry/${id}`, signal);

/**
 * Translation is Phase 4. The endpoint does not exist yet, so this will 404 — the UI
 * reports that plainly rather than pretending the button is broken. When the backend
 * lands, this starts working with no change here.
 */
export async function translate(id: number, lang: Lang, signal?: AbortSignal) {
  const res = await fetch(`/entry/${id}/translate?lang=${lang}`, { method: "POST", signal });
  if (!res.ok) throw new ApiError(res.status, `translation unavailable (${res.status})`);
  return (await res.json()) as { text: string; lang: Lang; model: string; cached: boolean };
}
