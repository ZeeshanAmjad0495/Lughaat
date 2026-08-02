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

.venv/bin/python -m unittest discover -s tests             # 153 tests

# Web PWA — proxies /search, /entry, /dictionaries to the API
cd web && npm install
npm run dev                                                # http://localhost:5173
npm test                                                   # 40 tests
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

Current corpus: **15,644 entries** — al-Ṣiḥāḥ 5,651, Lisān al-ʿArab 9,993.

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

**Normalization is a cross-language contract.** The Expo app searches offline in
TypeScript and must agree byte-for-byte with the Python build pipeline, or online and
offline search silently disagree. `tests/fixtures/normalize_vectors.json` is the
contract; both suites must pass it. ASCII-only case folding is deliberate — Python's
`casefold()` and JS's `toLowerCase()` diverge on `ß` and Turkish i.

**`indexes.print_pg_to_pg` is not used.** It is a lossy first-occurrence map: turath
splits one printed page into two or three logical pages, so Ṣiḥāḥ's 5,079 entries
collapse to 2,544 keys and 2,535 logical pages become unreachable. `page_index` is built from the pages array
instead, allowing duplicate `(vol, printed_page)` pairs.

**Citations anchor on the logical page** (1-based `pages[]` index), which is stable.
The printed `page` is nullable in the source.

## Known gaps

- Lisān now yields 9,484 unique roots against a commonly cited ~9,273 for the Dar Sadir
  edition. Being *over* suggests some remaining false positives, or normalization
  splitting what the count treats as one root. Not yet reconciled in either direction.
- 1,637 Lisān entries (16%) violate a باب/فصل radical invariant, but most of that is a
  source defect, not a parse defect: book 1687's headings index has **no level-1 entry
  for ث or ح**, so ~450 entries inherit the previous letter's section and cannot satisfy
  a constraint derived from it. Recorded as warnings; filtering on them would discard
  real content.
- A handful of prose tokens (`وتقول`, `يريد`, `طاووس`) satisfy the structural test by
  coincidence and are suppressed by an explicit stopword list rather than by structure.
  That list is spelling-based and will need re-auditing as dictionaries are added.
- ~20 al-Ṣiḥāḥ entries have a printed root that contradicts their own article
  (`[برق]` heading an article about يرقان). This is upstream corruption, currently
  passed through unflagged.
- `lughat.sqlite` is 119 MB because the FTS table stores its own copy of the normalized
  text. A contentless index would save roughly 37 MB and is likely right for mobile
  packs — but that should follow a real measurement, not an estimate.
- vol/page attribution has **never been verified against an external source**; no
  reachable digitisation shares this edition's pagination. Internal consistency passes.
- Redistribution licensing is unresolved. See `corpus/sources.md`.
- The Phase 3 audit's **React-correctness auditor crashed mid-run**, so component state
  is the one area that was never independently reviewed. Two state bugs were found by
  other auditors and fixed; there may be more.
- `aria-modal` dialogs use a JS focus trap rather than `inert` on the shell. Works, but
  `inert` would be the stronger guarantee.
- Root resolution is **73% top-1** on a hard hand-built set, with the correct root
  present in the candidate list 36/37 times. The residual misses are one class:
  normalization folds أ/إ/آ → ا, so hamzated roots like نأم collapse onto نام and
  outrank the hollow نوم for `نائم`. Fixing it means unfolding hamza, which contradicts
  the spec's matching rules — left as a deliberate tradeoff.
- The corpus analyzer (offline path) measured 56.8% recall@1 before the shape rules
  were added; it has not been re-measured since. The old headword-based benchmark is
  vacuous — `normalize_root(headword) == root` for all 15,644 entries, so it scores
  100% while testing nothing. A held-out inflected-form harness is still owed.
- ~348 Lisān entries are ingest junk filed under narrative roots (100 under `قال`
  alone). They dilute root-mode results and should be purged at the parser.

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

## Next

The Expo app. `web/src/lib/normalize.ts` is already the shared contract — it passes the
same golden fixture as the Python implementation, which is what makes offline search
safe to build.
