/**
 * Regression tests for the defects the Expo audit found in the network layer.
 *
 * Every one of these failed SILENTLY before: a 500, a captive-portal page, a proxy
 * that rewrites line endings and a connection cut mid-article all produced either
 * nothing at all on screen or a truncated translation presented as finished prose.
 * "The stream ended" is not "the translation is complete", and these pin that apart.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

const constants = vi.hoisted(() => ({
  default: { expoConfig: null as { hostUri?: string } | null, expoGoConfig: null },
}));
vi.mock("expo-constants", () => constants);

const streaming = vi.hoisted(() => ({ fetch: vi.fn() }));
vi.mock("expo/fetch", () => streaming);

const { ApiError, defaultApiBase, search, translate } = await import("./api");
import type { TranslateEvent } from "./api";

/** A Response-alike over a fixed list of chunks. */
function stream(
  chunks: string[],
  opts: { ok?: boolean; status?: number; ctype?: string | null; body?: boolean } = {},
) {
  const encoder = new TextEncoder();
  let i = 0;
  return {
    ok: opts.ok ?? true,
    status: opts.status ?? 200,
    headers: {
      get: (k: string) =>
        k.toLowerCase() === "content-type"
          ? opts.ctype === undefined
            ? "text/event-stream"
            : opts.ctype
          : null,
    },
    body:
      opts.body === false
        ? null
        : {
            getReader: () => ({
              read: async () =>
                i < chunks.length
                  ? { done: false, value: encoder.encode(chunks[i++]) }
                  : { done: true, value: undefined },
              cancel: async () => {},
              releaseLock: () => {},
            }),
          },
    json: async () => JSON.parse(chunks.join("")),
  };
}

const ev = (o: unknown) => `data: ${JSON.stringify(o)}\n\n`;

async function collect(res: ReturnType<typeof stream>) {
  streaming.fetch.mockResolvedValueOnce(res);
  const events: TranslateEvent[] = [];
  await translate(1, "en", (e) => events.push(e));
  return events;
}

beforeEach(() => {
  streaming.fetch.mockReset();
  constants.default.expoConfig = null;
});

describe("translate", () => {
  it("delivers events and resolves when the server sends done", async () => {
    const events = await collect(
      stream([
        ev({ type: "start", lang: "en", model: "m", source_chars: 10 }),
        ev({ type: "delta", text: "the " }),
        ev({ type: "delta", text: "book" }),
        ev({ type: "done", cached: false, chars: 8 }),
      ]),
    );
    expect(events.map((e) => e.type)).toEqual(["start", "delta", "delta", "done"]);
  });

  it("treats a cached reply as terminal", async () => {
    const events = await collect(
      stream([ev({ type: "cached", lang: "en", text: "x", model: "m", created_at: "" })]),
    );
    expect(events).toHaveLength(1);
  });

  it("rejects a 200 that is not an event stream", async () => {
    // A captive portal or a proxy error page. Previously: resolved, zero events, and
    // the panel unmounted — indistinguishable from a translation still in progress.
    streaming.fetch.mockResolvedValueOnce(
      stream(["<html>sign in</html>"], { ctype: "text/html" }),
    );
    await expect(translate(1, "en", () => {})).rejects.toThrow(/translation stream/);
  });

  it("rejects a stream that yields no events", async () => {
    streaming.fetch.mockResolvedValueOnce(stream([]));
    await expect(translate(1, "en", () => {})).rejects.toThrow(/translation stream/);
  });

  it("rejects a stream cut off before done", async () => {
    // The article was truncated mid-sentence and rendered as if it were complete.
    const events: TranslateEvent[] = [];
    streaming.fetch.mockResolvedValueOnce(
      stream([ev({ type: "start", lang: "en", model: "m", source_chars: 1 }), ev({ type: "delta", text: "half" })]),
    );
    await expect(translate(1, "en", (e) => events.push(e))).rejects.toThrow(/cut off/);
    expect(events.map((e) => e.type)).toEqual(["start", "delta"]);
  });

  it("parses CRLF separators", async () => {
    // A rewriting proxy makes every "\n\n" a "\r\n\r\n"; the old split saw one
    // unterminated event and dropped the whole translation without a word.
    const events = await collect(
      stream([
        `data: ${JSON.stringify({ type: "delta", text: "a" })}\r\n\r\n`,
        `data: ${JSON.stringify({ type: "done", cached: false, chars: 1 })}\r\n\r\n`,
      ]),
    );
    expect(events.map((e) => e.type)).toEqual(["delta", "done"]);
  });

  it("joins a payload split over several data lines", async () => {
    // Per the SSE spec the data lines of one event are joined with "\n" — so the split
    // has to fall where a newline is legal JSON whitespace. A payload cut mid-string
    // is unrecoverable by any conforming parser, not a defect in this one.
    const events = await collect(
      stream([
        `data: {"type":"delta",\ndata: "text":"x"}\n\n`,
        ev({ type: "done", cached: false, chars: 1 }),
      ]),
    );
    expect(events[0]).toEqual({ type: "delta", text: "x" });
  });

  it("survives a chunk boundary inside an event", async () => {
    const events = await collect(
      stream([
        `data: {"type":"del`,
        `ta","text":"split"}\n\n`,
        ev({ type: "done", cached: false, chars: 5 }),
      ]),
    );
    expect(events).toEqual([
      { type: "delta", text: "split" },
      { type: "done", cached: false, chars: 5 },
    ]);
  });

  it("ignores a malformed event without aborting the stream", async () => {
    const events = await collect(
      stream([
        "data: {not json\n\n",
        ev({ type: "delta", text: "ok" }),
        ev({ type: "done", cached: false, chars: 2 }),
      ]),
    );
    expect(events.map((e) => e.type)).toEqual(["delta", "done"]);
  });

  it("surfaces the server's own detail on a failure", async () => {
    streaming.fetch.mockResolvedValueOnce(
      stream([JSON.stringify({ detail: "translator exploded" })], { ok: false, status: 500 }),
    );
    await expect(translate(1, "en", () => {})).rejects.toThrow("translator exploded");
  });

  it("reports a missing body as an error rather than a 200", async () => {
    streaming.fetch.mockResolvedValueOnce(stream([], { body: false }));
    await expect(translate(1, "en", () => {})).rejects.toThrow(ApiError);
  });

  it("resolves quietly when the caller aborts", async () => {
    const ac = new AbortController();
    ac.abort();
    streaming.fetch.mockResolvedValueOnce(stream([]));
    await expect(translate(1, "en", () => {}, ac.signal)).resolves.toBeUndefined();
  });
});

describe("search response validation", () => {
  const ok = (body: unknown) => ({
    ok: true,
    status: 200,
    json: async () => body,
  });

  it("rejects a 200 whose shape is not a search response", async () => {
    // A proxy envelope: `{ok:true,data:{...}}`. The unchecked cast rendered the
    // masthead and nothing else, with no error anywhere on screen.
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(ok({ ok: true, data: { hits: [] } })));
    await expect(search({ q: "كتب" })).rejects.toThrow(/unexpected search response/);
  });

  it("rejects a 200 that is not JSON at all", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: async () => {
          throw new Error("not json");
        },
      }),
    );
    await expect(search({ q: "كتب" })).rejects.toThrow(/did not return JSON/);
  });

  it("accepts a well-formed response", async () => {
    const body = {
      query: "كتب",
      normalized: "كتب",
      mode: "root",
      explicit_root: false,
      analyzer: "camel",
      roots: [],
      returned: 0,
      matched: 0,
      truncated: false,
      limit: 50,
      offset: 0,
      groups: [],
    };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(ok(body)));
    await expect(search({ q: "كتب" })).resolves.toMatchObject({ matched: 0 });
  });
});

describe("defaultApiBase", () => {
  it("falls back to loopback with no dev server", () => {
    expect(defaultApiBase()).toBe("http://127.0.0.1:8000");
  });

  it("takes the host from a bare host:port", () => {
    constants.default.expoConfig = { hostUri: "192.168.1.5:8081" };
    expect(defaultApiBase()).toBe("http://192.168.1.5:8000");
  });

  it("does not mistake a scheme for the host", () => {
    // split(":")[0] produced the host "exp", so every request went to http://exp:8000.
    constants.default.expoConfig = { hostUri: "exp://192.168.1.5:8081" };
    expect(defaultApiBase()).toBe("http://192.168.1.5:8000");
  });

  it("keeps an IPv6 literal bracketed", () => {
    // split(":")[0] produced "[", i.e. the base URL "http://[:8000".
    constants.default.expoConfig = { hostUri: "[fe80::1cbf:2eff:fe00:1]:8081" };
    expect(defaultApiBase()).toBe("http://[fe80::1cbf:2eff:fe00:1]:8000");
  });

  it("handles a tunnel hostname", () => {
    constants.default.expoConfig = { hostUri: "u-anonymous-8081.exp.direct" };
    expect(defaultApiBase()).toBe("http://u-anonymous-8081.exp.direct:8000");
  });
});
