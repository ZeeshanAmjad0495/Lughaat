/**
 * Client for the Lughat API.
 *
 * The native app is a pure API client — there is no on-device corpus — so this file
 * and the reachability of the server are the whole data layer.
 *
 * Streaming uses `expo/fetch` rather than the global `fetch`. React Native's built-in
 * fetch is XHR-backed and its Response has no `body`, so a server-sent-event stream
 * cannot be read incrementally through it; `expo/fetch` returns a real
 * `ReadableStream`. Translations take the better part of a minute to their first
 * token, so streaming is not a nicety here.
 */

import { fetch as streamingFetch } from "expo/fetch";
import Constants from "expo-constants";

export type Mode = "root" | "headword" | "fulltext";
export type Lang = "en" | "ur";

export interface RootCandidate {
  root: string;
  score: number;
  source: string;
  masked: boolean;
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
  returned: number;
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
  page_notes: string | null;
  slug: string;
  title_ar: string;
  title_en: string;
  author: string;
  died_hijri: number | null;
  translations: Record<string, { text: string; model: string; created_at: string }>;
}

export class ApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
    this.name = "ApiError";
  }
}

/**
 * Best guess at where the API lives.
 *
 * `localhost` is wrong on every real device and on the Android emulator, so in
 * development we reuse the host Metro is already being served from — that is by
 * definition an address the device can reach. The user can override it in Settings,
 * which is the only reliable answer for a physical device on a different network.
 */
export function defaultApiBase(): string {
  const hostUri =
    Constants.expoConfig?.hostUri ??
    (Constants.expoGoConfig as { debuggerHost?: string } | undefined)?.debuggerHost;
  const host = hostUri?.split(":")[0];
  return host ? `http://${host}:8000` : "http://127.0.0.1:8000";
}

let apiBase = defaultApiBase();

export const getApiBase = () => apiBase;
export const setApiBase = (url: string) => {
  apiBase = url.replace(/\/+$/, "");
};

async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(`${apiBase}${path}`, {
    signal,
    headers: { accept: "application/json" },
  });
  if (!res.ok) {
    let detail = `${res.status}`;
    try {
      const body = await res.json();
      if (typeof body?.detail === "string") detail = body.detail;
    } catch {
      /* non-JSON error body; the status is all we have */
    }
    throw new ApiError(res.status, detail);
  }
  return (await res.json()) as T;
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
  return getJson<SearchResponse>(`/search?${qs}`, signal);
}

export const getDictionaries = (signal?: AbortSignal) =>
  getJson<Dictionary[]>("/dictionaries", signal);

export const getEntry = (id: number, signal?: AbortSignal) =>
  getJson<FullEntry>(`/entry/${id}`, signal);

export const getHealth = (signal?: AbortSignal) =>
  getJson<{ status: string; entries: number; translation: { configured: boolean } }>(
    "/health",
    signal,
  );

export type TranslateEvent =
  | { type: "start"; lang: Lang; model: string; source_chars: number }
  | { type: "cached"; lang: Lang; text: string; model: string; created_at: string }
  | { type: "delta"; text: string }
  | { type: "warning"; message: string }
  | { type: "error"; message: string }
  | { type: "done"; cached: boolean; chars: number; model?: string };

/**
 * Stream a translation, invoking `onEvent` per server-sent event.
 *
 * Parsed by hand: EventSource does not exist in React Native, only does GET, and
 * cannot be aborted cleanly. A chunk boundary can land mid-event, so whatever follows
 * the last blank-line separator stays buffered.
 */
export async function translate(
  id: number,
  lang: Lang,
  onEvent: (e: TranslateEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await streamingFetch(`${apiBase}/entry/${id}/translate?lang=${lang}`, {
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
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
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
  } finally {
    // Release the lock even if the caller aborts mid-stream, or the connection is
    // held open until GC.
    reader.releaseLock();
  }
}
