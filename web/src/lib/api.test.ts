import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, getEntry, search, translate } from "./api";

const ok = (body: unknown) =>
  Promise.resolve(new Response(JSON.stringify(body), {
    status: 200, headers: { "content-type": "application/json" },
  }));

/** Typed so `mock.calls[0][0]` is a string rather than an inferred empty tuple. */
const spy = () => vi.fn((_url: string, _init?: RequestInit) => ok({ groups: [] }));

afterEach(() => vi.unstubAllGlobals());

describe("api client", () => {
  it("encodes Arabic and options into the query string", async () => {
    const fetchMock = spy();
    vi.stubGlobal("fetch", fetchMock);
    await search({ q: "كتب", mode: "fulltext", dicts: ["al-sihah"], limit: 10, offset: 5 });
    const url = fetchMock.mock.calls[0][0];
    expect(url).toContain(encodeURIComponent("كتب"));
    expect(url).toContain("mode=fulltext");
    expect(url).toContain("dicts=al-sihah");
    expect(url).toContain("offset=5");
  });

  it("passes the جذر: override through untouched", async () => {
    const fetchMock = spy();
    vi.stubGlobal("fetch", fetchMock);
    await search({ q: "جذر:كتب" });
    expect(decodeURIComponent(fetchMock.mock.calls[0][0])).toContain("جذر:كتب");
  });

  it("surfaces the API's detail message", async () => {
    vi.stubGlobal("fetch", () =>
      Promise.resolve(new Response(JSON.stringify({ detail: "unknown dictionaries: nope" }), {
        status: 400, headers: { "content-type": "application/json" },
      })));
    await expect(search({ q: "x" })).rejects.toThrow(/unknown dictionaries/);
  });

  it("does not choke on a non-JSON error body", async () => {
    vi.stubGlobal("fetch", () => Promise.resolve(new Response("<html>502</html>", { status: 502 })));
    await expect(getEntry(1)).rejects.toBeInstanceOf(ApiError);
  });

  it("reports a missing translation endpoint as 404, not a crash", async () => {
    vi.stubGlobal("fetch", () => Promise.resolve(new Response("", { status: 404 })));
    await expect(translate(1, "en")).rejects.toMatchObject({ status: 404 });
  });
});
