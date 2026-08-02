# Lughat

Personal Arabic dictionary aggregator. One search box: type an Arabic word in any
form, get the full entry for its root from every dictionary in the corpus, side by
side, with on-demand translation.

Status: **Phases 0-4 complete for two dictionaries.** Corpus ingested, parsed,
searchable over HTTP, readable in an installable PWA, and translatable on demand.

## Quick start

```bash
# Ingestion — no dependencies, stdlib only
python3 -m ingest.turath 23235 corpus/al-sihah/raw.json   # download a book
python3 -m ingest.build                                    # parse + build lughat.sqlite

# API — see requirements.txt
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn api.main:app --reload                    # http://localhost:8000/docs

.venv/bin/python -m unittest discover -s tests             # 172 tests

# Web PWA — proxies /search, /entry, /dictionaries to the API
cd web && npm install
npm run dev                                                # http://localhost:5173
npm test                                                   # 51 tests
```

Phases 0-1 need no third-party packages at all: Python 3.11+ and its bundled `sqlite3`
(with FTS5, which stock builds have) run the whole ingestion pipeline.

## What exists

| Path | Purpose |
|---|---|
| `ingest/turath.py` | Download turath.io dumps; de-obfuscate their JSON keys |
| `ingest/parsers/base.py` | Page stream, offset→page mapping, breadcrumbs, page index |
| `ingest/parsers/sihah.py` | al-Ṣiḥāḥ (23235) |
| `ingest/parsers/lisan.py` | Lisān al-ʿArab (1687) |
| `ingest/build.py` | Parse all registered dictionaries into SQLite |
| `lughat/normalize.py` | Arabic normalization — the single source of truth for matching |
| `lughat/schema.sql` | Corpus schema |
| `lughat/dictionaries.py` | Registry; add a row + a parser to add a dictionary |
| `lughat/analyzer/camel.py` | CAMeL Tools root analysis (server-only, GPL-2) |
| `lughat/analyzer/corpus.py` | Root lookup from our own corpus — the offline path |
| `lughat/search.py` | Search pipeline: normalize → analyse → group by dictionary |
| `api/main.py` | FastAPI app: `/search`, `/entry/{id}`, `/dictionaries`, `/health` |
| `lughat/translate.py` | DeepSeek streaming client, prompts, chunking |
| `web/src/App.tsx` | Single-page reader: search, chips, chronological results |
| `web/src/lib/normalize.ts` | TypeScript half of the normalization contract |
| `web/src/components/` | `DictionaryCard`, `SettingsSheet` |
| `corpus/sources.md` | Provenance, formats, licensing status |

Current corpus: **15,213 entries** — al-Ṣiḥāḥ 5,651, Lisān al-ʿArab 9,562.

## Design decisions worth knowing

**One parser per dictionary, not a generic one.** The dump *format* is uniform; the
headword *convention* is not. al-Ṣiḥāḥ prints roots in brackets and its headings index
agrees with them. Lisān has 760 headings for ~9,000 roots, so its roots are recoverable
only from running text. Tāj al-ʿArūs marks them with `<span data-type="title">`, half
letter-spaced (`ع س ك ر`) and half solid. A generic parser would have to be wrong
somewhere.

**Lisān's headwords are found by shape, then confirmed by structure.** Absence of
harakat is a strong signal — body text is fully vocalized, headwords usually are not —
but it is *not sufficient*: turath vocalizes headwords across long stretches (`جَعَلَ:`),
and an unvocalized-only detector silently dropped 443 roots, gluing their articles onto
whatever preceded them. Vocalized candidates are therefore admitted only when the root
agrees with the radical implied by its باب/فصل section, which is what separates a real
headword from a sentence that happens to end in a colon. The colon also sometimes falls
on the *following* line; requiring it inline collapsed the entire final chapter (68
pages, 35 entries) into one 232,644-character row.

**Editorial footnotes are separated from bodies into `page_notes`.** The apparatus below
each page's `_________` rule is the modern editor's, not the lexicographer's. Inlined, it
contaminated 51.2% of Ṣiḥāḥ entries, severed sentences mid-quotation, and — because an
entry starting low on a page inherits the notes of entries above it — attached to the
wrong root 31.1% of the time. It also made al-Zamakhsharī (d. 538 AH) a search hit inside
al-Jawharī (d. 393 AH).

**Splitting runs over the concatenated page stream, never page by page.** Entry bodies
routinely cross page breaks — in Tāj, 14,447 of 21,562 pages contain no headword marker
at all.

**Breadcrumbs anchor on `id=toc-N` character offsets, not `heading.page`.** Several
headings share a page: in Ṣiḥāḥ, entries `اا` and `بابا` both sit on logical page 52 but
belong to `فصل الالف` and `فصل الباء` respectively. Page-granular lookup mis-assigns
every entry preceding a mid-page section break. `tests/test_parsers.py` locks this in.

**Vocalized Arabic is not searchable in SQLite, and no tokenizer flag fixes it.**
`unicode61 remove_diacritics` treats harakat as token *separators*, so `كَتَبَ` indexes
as three single-letter tokens under `remove_diacritics` 0, 1 and 2 alike. Hence
`entries.body` (original, for display) and `entries_fts.body_norm` (normalized, for
matching) are separate.

**The mobile app is an API client, not an offline database.** No SQLite pack ships to
the phone. That closes a large amount of would-be work — no per-dictionary packs, no
download manager, no on-device FTS — and it means the corpus-derived analyzer's job is
to be a *server-side* fallback when CAMeL is unavailable rather than the sole analyzer.

**Normalization is still a cross-language contract**, because the client normalizes
query text before display and comparison. `tests/fixtures/normalize_vectors.json` is
the contract and both suites pass it. ASCII-only case folding is deliberate — Python's
`casefold()` and JS's `toLowerCase()` diverge on `ß` and Turkish i.

**`indexes.print_pg_to_pg` is not used.** It is a lossy first-occurrence map: turath
splits one printed page into two or three logical pages, so Ṣiḥāḥ's 5,079 entries
collapse to 2,544 keys and 2,535 logical pages become unreachable. `page_index` is built from the pages array
instead, allowing duplicate `(vol, printed_page)` pairs.

**Citations anchor on the logical page** (1-based `pages[]` index), which is stable.
The printed `page` is nullable in the source.

## Corpus quality

**Citations are verified.** Five roots per dictionary (كتب، ضرب، صبر، علم، حمد) were
checked against page images of the printed editions — لسان العرب، دار صادر – بيروت،
١٥ ج and الصحاح، تحقيق أحمد عبد الغفور عطار، دار العلم للملايين، الطبعة الرابعة، ٦ ج.
**All ten matched on both volume and page.** Folios were read visually off the images,
so no page offset was assumed.

A `page` is where an entry *begins*, not a range; entries routinely start mid-column and
run over several pages. One known ambiguity: al-Ṣiḥāḥ vol 1 pp. 3–19 exist both in the
editor's separately-paginated introduction and in the body. No entry falls there.

## Root resolution — measured

`.venv/bin/python -m bench.root_recall` reports both, because they answer different
questions:

| gold set | full pipeline | corpus analyzer alone |
|---|---|---|
| **curated** (60 hand-written pairs, ground truth) | **90.0% top-1**, 98.3% top-3, **100% in-list** | 76.7% top-1 |
| **held-out** (1,000 inflected forms from entry bodies, CALIMA as reference) | 93.4% top-1, 99.5% top-3 | 78.9% top-1 |

The curated set deliberately over-samples the classes that break — hollow, defective,
assimilated, geminate, hamzated, quadriliteral, reduplicated, heavily-cliticised. A
benchmark of sound triliterals would flatter. The held-out set measures *agreement with
CALIMA*, not truth, and is labelled as such.

What moved the number from 73% to 90% was a **morphological prior**, not tuning: a root
that provably explains the surface (ق.و.ل explains قال, قائل, يقول) outranks one that
merely happens to be spelled like it. `قال` is itself an entry, so the literal match was
winning on a technicality.

The previous benchmark scored 100% while testing nothing — it fed each entry's own
headword back, and `normalize_root(headword) == root` holds for every entry.

## Known gaps

- Lisān yields **9,370 unique roots** against a commonly cited ~9,273 — 1.0% over, down
  from 9,484. Two spurious classes were identified and removed: 24 bare باب headings
  filed as roots, and 51 definite-article words (الاصمعي, الكسائي — names, not roots).
  The residual ~97 is within how differently the cited figure may count particles.
- **1,171 Lisān entries (12%) violate a باب/فصل radical invariant.** Down from 1,637.
  The remainder is mostly a source defect: Lisān omits `فصل` headings inside several
  `باب` sections, so entries inherit the previous one. Synthesising those the way the
  missing `باب` sections were synthesised was tried and **reverted** — it opened bogus
  sections and admitted more junk than it fixed (see the note in `lisan.py`).
- **al-Ṣiḥāḥ root corrections are a hand-verified table of 7**, not an algorithm. Three
  automatic detectors were built and discarded; each rewrote correct roots (`كتب → كتت`,
  `بعث → بغث`). Other corrupt roots the audit named but did not verify are still
  uncorrected.
- Six curated cases still miss at top-1, all the same shape: the surface form is *also*
  an attested root (قال، نام، سار، كان), so it competes with the root it derives from.
  The correct root is at rank 2 in every case and the UI surfaces both.
- The corpus analyzer alone is weakest on **hollow roots (33% top-1)** and on heavily
  cliticised forms (50%, half returning nothing). It is a server-side fallback for when
  CAMeL is unavailable, not the primary path.
- turath's own transcription is imperfect — al-Ṣiḥāḥ's حمد entry reads التمحيد for
  التحميد. Upstream, not ours, and not systematically surveyed.
- React component state was never independently audited (the auditor crashed); a
  re-run is in progress.
- `aria-modal` dialogs use a JS focus trap rather than `inert` on the shell.

## Closed, deliberately

- **Mobile offline database** — not built. The Expo app calls the API, so there is no
  pack to ship, size, or keep in sync. This also retires the contentless-FTS question.
- **Redistribution licensing** — personal use only, nothing is shipped to a store.

## API

| Endpoint | Notes |
|---|---|
| `GET /search?q=&dicts=&mode=&limit=&offset=` | `mode` = `root` (default) / `headword` / `fulltext` |
| `GET /entry/{id}` | Full body plus that page's editorial apparatus |
| `GET /dictionaries` | Chronological, with entry counts |
| `GET /health` | Entry count, analyzer status, translation config |
| `POST /entry/{id}/translate?lang=en\|ur` | Server-sent events; cached after the first call |

**Counting:** `returned` is how many rows are in the payload; `matched` is how many
exist. They are separate fields because conflating them hid truncation — 10,649 matches
for قال were once reported as 400. Each group carries its own `matched` and `truncated`,
and `offset` pages through.

Prefix a query with `جذر:` to look a root up directly and skip analysis — the escape
hatch for when the analyzer guesses wrong. Candidate roots come back ranked, each
tagged with its `source` (`camel` / `corpus` / `literal` / `stripped`), whether it is
`masked` (expanded from a CALIMA `#` weak radical), and whether it is `attested` in the
corpus. Several roots are returned when the word is genuinely ambiguous — `باع` yields
both بوع and بيع — rather than the pipeline guessing.

## Web UI

Editorial, manuscript-inflected: warm paper rather than white, hairline rules rather
than shadows, folio-style citation metadata, and a chronological spine down the page so
the eye reads the sequence as a tradition developing rather than as unrelated boxes.
Headwords are rubricated in madder, following the manuscript convention.

- **Amiri** for Arabic — a revival of the Bulaq Press naskh these lexica were actually
  printed in. Self-hosted (336 KB), because a service worker cannot precache a
  cross-origin CDN font and offline reading is the point of installing the app.
- **Line-height 2.05** on entry bodies. Arabic harakat sit above *and* below the
  baseline and collide at normal leading; this corpus is fully vocalized.
- Long entries open collapsed behind a **fade mask** rather than a hard cut, and expand
  by fetching the full body — search returns only a 320-character preview.
- Root candidates appear as chips when the analyzer is unsure, each showing its score
  and greying out roots no dictionary attests. `باع` offers بيع and بوع; picking one
  rewrites the query as `جذر:…`.
- Dark mode via `prefers-color-scheme` plus a manual override, `prefers-reduced-motion`
  respected, 44px touch targets, 16px minimum input size (below that iOS zooms).

## Translation

`POST /entry/{id}/translate?lang=en|ur` streams server-sent events: `start`, many
`delta`, then `done` — or a single `cached` event when the translation already exists.

- **Cached permanently.** `translations` is keyed `(entry_id, lang)`, so the provider is
  never called twice for the same pair. Measured: 45.4 s cold, **0.09 s** warm. The
  corpus is immutable, so a translation cannot go stale.
- **A failed generation is deliberately not cached** — one provider hiccup must not
  poison an entry for good.
- **Chunked at ~3,000 words** on paragraph boundaries. An over-long paragraph is sent
  whole rather than cut, because splitting inside one separates a quoted verse from the
  prose introducing it.
- **Streamed** because first-token latency against `deepseek-v4-flash` measured ~45-56 s.
  Without streaming that is a dead spinner; with it, prose arrives as it generates.
- The prompt requires shawāhid reproduced in the original Arabic followed by a
  translation, technical terms transliterated with a one-time gloss, transmitter names
  left transliterated, and no commentary. Verified against a real entry.
- The key lives in `.env` (gitignored) and never leaves the server. Both clients call
  the API.

Urdu renders in Noto Nastaliq Urdu, fetched on demand and deliberately excluded from the
service-worker precache — most readers never switch to Urdu and it is 156 KB.

## Native app (`mobile/`)

Expo SDK 57 / React Native 0.86, TypeScript. An **API client** — there is no on-device
corpus, so no packs to ship, size or keep in sync.

```bash
cd mobile && npm install
npm run fonts        # Amiri + Nastaliq TTFs (RN cannot use the web app's woff2)
npm start            # then i / a / w
npm test             # 14 tests
```

- **Streaming uses `expo/fetch`, not the global `fetch`.** React Native's fetch is
  XHR-backed and its Response has no `body`, so an SSE stream cannot be read
  incrementally through it. `expo/fetch` returns a real `ReadableStream`. Verified
  end to end: a translation streamed and cached in 69 s, and the second request
  returned from cache in **104 ms**.
- **The API address is a setting.** `localhost` is wrong on every physical device and
  on the Android emulator, so the default is derived from the host Metro is already
  served from — by definition an address the device can reach — and is overridable.
  Cleartext to a local IP is enabled for both platforms; without it the OS blocks it.
- Same design language as the web client, same tokens including the contrast-corrected
  `inkFaint` and `controlBorder`, same 44 px touch targets, same Arabic-Indic numerals.
- The dictionary-toggle rules are ported *with* their bug history, and the tests come
  with them: a port is exactly where a fixed defect quietly returns.

## Next

Remaining dictionaries (Tāj al-ʿArūs 7030, al-Qāmūs 7283, Kitāb al-ʿAyn 1682, …) — the
registry plus one parser per book is all each needs. Lane's Lexicon is not on turath;
see `corpus/sources.md` for the source and its licence.
