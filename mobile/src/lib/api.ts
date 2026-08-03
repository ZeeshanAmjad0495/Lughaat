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
 *
 * Parsed with `URL` rather than `split(":")`: the latter turned `exp://192.168.1.5:8081`
 * into the host `exp` and `[::1]:8081` into `[`, both of which produce a base URL that
 * fails every request with no hint as to why.
 */
export function defaultApiBase(): string {
  const hostUri =
    Constants.expoConfig?.hostUri ??
    (Constants.expoGoConfig as { debuggerHost?: string } | undefined)?.debuggerHost;
  const host = hostUri ? parseHost(hostUri) : null;
  return host ? `http://${host}:8000` : "http://127.0.0.1:8000";
}

function parseHost(hostUri: string): string | null {
  try {
    const { hostname } = new URL(hostUri.includes("://") ? hostUri : `http://${hostUri}`);
    if (!hostname) return null;
    // `hostname` KEEPS the brackets on an IPv6 literal, so only an unbracketed one
    // needs them added — wrapping unconditionally yields `http://[[fe80::1]]:8000`.
    return hostname.includes(":") && !hostname.startsWith("[") ? `[${hostname}]` : hostname;
  } catch {
    return null;
  }
}

let apiBase = defaultApiBase();

export const getApiBase = () => apiBase;
export const setApiBase = (url: string) => {
  apiBase = url.replace(/\/+$/, "");
};

/**
 * A 200 is not a contract. The server can be replaced by a captive portal, a proxy
 * error envelope or a different version of itself, and an unchecked `as T` turns all
 * three into a blank screen with no error — the reader is told nothing at all.
 */
function isSearchResponse(b: unknown): b is SearchResponse {
  const o = b as SearchResponse;
  return (
    !!o &&
    typeof o === "object" &&
    typeof o.matched === "number" &&
    typeof o.returned === "number" &&
    typeof o.normalized === "string" &&
    Array.isArray(o.roots) &&
    Array.isArray(o.groups)
  );
}

function isDictionaryList(b: unknown): b is Dictionary[] {
  return (
    Array.isArray(b) &&
    b.every((d) => d && typeof d.slug === "string" && typeof d.title_ar === "string")
  );
}

function isFullEntry(b: unknown): b is FullEntry {
  const o = b as FullEntry;
  return !!o && typeof o === "object" && typeof o.id === "number" && typeof o.body === "string";
}

async function getJson<T>(
  path: string,
  signal: AbortSignal | undefined,
  guard: (b: unknown) => b is T,
  what: string,
): Promise<T> {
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
  let body: unknown;
  try {
    body = await res.json();
  } catch {
    throw new ApiError(res.status, `${apiBase} did not return JSON`);
  }
  if (!guard(body)) {
    throw new ApiError(res.status, `unexpected ${what} from ${apiBase}`);
  }
  return body;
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
  return getJson(`/search?${qs}`, signal, isSearchResponse, "search response");
}

export const getDictionaries = (signal?: AbortSignal) =>
  getJson("/dictionaries", signal, isDictionaryList, "dictionary list");

export const getEntry = (id: number, signal?: AbortSignal) =>
  getJson(`/entry/${id}`, signal, isFullEntry, "entry");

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
 * No event within this long means the stream is wedged.
 *
 * Two windows, not one. The server emits `start` the moment it accepts the request,
 * so silence before it means we never really connected — 30s is already generous.
 * The `start`→first-`delta` gap is the model thinking and legitimately runs 45–70s,
 * so the between-events window has to be several times that or a healthy translation
 * gets killed. Without any timeout at all a black-holed socket hangs forever: Android
 * OkHttp is configured with 0 (infinite) timeouts.
 */
const CONNECT_STALL_MS = 30_000;
const STREAM_STALL_MS = 180_000;

/** A body with no event separator this far in is not an event stream. */
const MAX_BUFFER = 1_048_576;

/**
 * Stream a translation, invoking `onEvent` per server-sent event.
 *
 * Parsed by hand: EventSource does not exist in React Native, only does GET, and
 * cannot be aborted cleanly. A chunk boundary can land mid-event, so whatever follows
 * the last blank-line separator stays buffered.
 *
 * Resolving is a promise that the translation *finished*, so every way of ending
 * without one throws: a non-SSE content type, a body that yields no events at all, and
 * a connection that closes before the server's terminal `done`. Treating "the stream
 * ended" as "the translation is complete" rendered a truncated article as finished
 * prose, and rendered a 500 as nothing whatsoever.
 */
export async function translate(
  id: number,
  lang: Lang,
  onEvent: (e: TranslateEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  // Composed so a stall can abort the socket without the caller's signal being aborted;
  // the two cases have to stay distinguishable, since only one of them is an error.
  const internal = new AbortController();
  const forward = () => internal.abort();
  if (signal) {
    if (signal.aborted) return;
    signal.addEventListener("abort", forward);
  }
  let stalled = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const arm = (ms: number) => {
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => {
      stalled = true;
      internal.abort();
    }, ms);
  };

  try {
    arm(CONNECT_STALL_MS);
    const res = await streamingFetch(`${apiBase}/entry/${id}/translate?lang=${lang}`, {
      method: "POST",
      headers: { accept: "text/event-stream" },
      signal: internal.signal,
    });

    if (!res.ok) {
      // The server's own detail is far more useful than the status: read it before
      // throwing, and drain the body either way so the native request can finish.
      let detail = `translation unavailable (${res.status})`;
      try {
        const body = await res.json();
        if (typeof body?.detail === "string") detail = body.detail;
      } catch {
        /* non-JSON error body */
      }
      throw new ApiError(res.status, detail);
    }
    const ctype = res.headers.get("content-type") ?? "";
    if (!ctype.includes("text/event-stream")) {
      throw new ApiError(res.status, "the server did not return a translation stream");
    }
    if (!res.body) {
      throw new ApiError(res.status, "the translation stream was empty");
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let events = 0;
    let sawTerminal = false;
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        // Normalised because a rewriting proxy may deliver CRLF, which would make every
        // separator invisible to the split and silently drop the entire translation.
        buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
        if (buffer.length > MAX_BUFFER && !buffer.includes("\n\n")) {
          throw new ApiError(res.status, "the server did not return a translation stream");
        }
        const parts = buffer.split("\n\n");
        buffer = parts.pop() ?? "";
        for (const part of parts) {
          // An event's data may be split over several `data:` lines, which are joined
          // with newlines to form one payload — parsing them separately loses the event.
          const data = part
            .split("\n")
            .filter((l) => l.startsWith("data:"))
            .map((l) => l.slice(5).trim())
            .join("\n");
          if (!data) continue;
          let event: TranslateEvent;
          try {
            event = JSON.parse(data) as TranslateEvent;
          } catch {
            continue; /* a malformed event must not abort a translation in progress */
          }
          events += 1;
          arm(STREAM_STALL_MS);
          if (event.type === "done" || event.type === "cached") sawTerminal = true;
          onEvent(event);
        }
      }
    } finally {
      // `releaseLock` does NOT close the connection — cancel does. Abort happens to work
      // because expo/fetch wires the signal to the native task, but a reader left
      // uncancelled here would hold a live socket.
      reader.cancel().catch(() => {});
    }

    if (!events) {
      throw new ApiError(200, "the server did not return a translation stream");
    }
    if (!sawTerminal) {
      throw new ApiError(200, "الترجمة انقطعت قبل اكتمالها · the translation was cut off");
    }
  } catch (e) {
    if (stalled) {
      throw new ApiError(408, "لم يستجب الخادم · the server stopped responding");
    }
    if (signal?.aborted) return; // the caller cancelled; not an error
    throw e;
  } finally {
    if (timer) clearTimeout(timer);
    signal?.removeEventListener("abort", forward);
  }
}
