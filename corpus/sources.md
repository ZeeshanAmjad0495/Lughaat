# Corpus sources

Every file under `corpus/<slug>/raw.json` is stored **exactly as the server sent it**,
including turath's obfuscated JSON keys. Decoding happens at read time via
`ingest.turath.load_book`, so the archive stays byte-verifiable against the recorded
hash.

## Fetched

| Slug | Dictionary | Author (d. AH) | turath/Shamela ID | Pages | Headings | Bytes | SHA-256 |
|---|---|---|---|---|---|---|---|
| `al-sihah` | الصحاح تاج اللغة وصحاح العربية | الجوهري (393) | 23235 | 5,081 | 6,333 | 7,725,915 | `393a378089b63819e9c832443258522533661ec563a0178e887258715f36b305` |
| `lisan-al-arab` | لسان العرب | ابن منظور (711) | 1687 | 8,101 | 760 | 47,873,147 | `8130743fef4f5a54fa472e979401fd4952c1c48367a57a1a6015f70ea71ef615` |

Both fetched 2026-08-01 from `https://files.turath.io/books-v3/{id}.json`.
Server validators recorded for conditional re-fetch:

| Slug | ETag | Last-Modified |
|---|---|---|
| `al-sihah` | `W/"dg5nowtlltda4llcr"` | Tue, 03 Feb 2026 21:48:42 GMT |
| `lisan-al-arab` | `W/"dg5nna32becqsi35n"` | Tue, 03 Feb 2026 21:46:34 GMT |

Machine-readable provenance: `corpus/_provenance.json`.

## Format

Top level, after key expansion:

```
{ meta:    { id, name, type, printed, pdf_links, info, info_long, version,
             author_id, cat_id, date_built, author_page_start },
  indexes: { volumes, headings, print_pg_to_pg, volume_bounds, page_map,
             page_headings, non_author },
  pages:   [ { text: str, vol: str, page: int|null }, ... ] }
```

Notes that affect the parsers:

- **Keys are obfuscated.** The first 21 keys are single Arabic combining marks
  U+064B..U+065F; `KEY_TABLE[ord(ch) - 0x064B]` recovers them. Decode the *parsed*
  object, never the raw response text — page text contains the same combining marks
  and a text-level regex corrupts it.
- **`meta`/`indexes` are sparse and untyped.** Optional keys vary per book; scalars are
  `int` in some books and `str` in others. Always `.get()` and coerce.
- **The logical page id is the 1-based `pages[]` index**, not `page`. `page` is the
  *printed* page and is nullable (Lisān has 4 nulls, Ṣiḥāḥ 2). `vol` is always a string.
- **`indexes.headings[].page` is a logical page**, verified by probe.
- **Do not use `print_pg_to_pg` as a reverse index.** It is a lossy first-occurrence
  map. turath splits one printed page into two or three logical pages, so a single
  `(vol, printed_page)` key legitimately maps to several; in Ṣiḥāḥ 5,079 non-null
  entries collapse to 2,544 keys and 2,535 logical pages become unreachable. Build a
  `(vol, printed_page) -> logical_page[]` table allowing multiple hits instead.
  Lisān happens to be a bijection and will pass a buggy implementation.
- **Editorial footnotes are page-foot apparatus, below a `_________` rule.** They are
  the modern editor's, not the lexicographer's, and must be separated from entry
  bodies — see `page_notes`. Left inline they attach to the wrong root 31% of the time,
  because an entry starting low on a page inherits the notes of entries above it.
- **Only inline tag is** `<span data-type="title" id=toc-N>…</span>`, where `N` is a
  1-based index into `indexes.headings`. A few spans nest malformedly.
- **Honorific ligatures** (U+FDFA ﷺ and friends) appear in body text and break
  tokenizers; strip or expand before FTS5.

## Entry detection differs per dictionary

Confirmed against the downloaded files:

- **al-Ṣiḥāḥ** — headings *are* roots, printed in brackets at line start. The bracket
  contents must be parsed permissively: a strict `[ء-ي]{2,7}` misses headwords carrying
  a footnote marker (`[بربخ (١)]`), harakat (`[آدَ]`), a space (`[ط س]`) or a single
  letter. 5,651 entries, 5,521 unique roots.
- **Lisān al-ʿArab** — headings are useless (760 for ~9,000 roots). Roots appear in
  running text as a token followed by a colon. Absence of harakat is a *strong* signal
  but **not sufficient**: turath vocalizes headwords across long stretches (`جَعَلَ:`),
  and requiring an unvocalized token drops 443 roots. Vocalized candidates are admitted
  only when the root agrees with the radical implied by its باب/فصل section. The colon
  also sometimes falls on the *next* line — the entire final chapter is typeset that
  way. 9,993 entries, 9,484 unique roots.

## Not yet fetched

Remaining v1 targets, IDs verified by fetch but not downloaded (per the working rule to
start with two dictionaries): Tāj al-ʿArūs 7030 · al-Qāmūs al-Muḥīṭ 7283 ·
Kitāb al-ʿAyn 1682 · Maqāyīs al-Lugha 21710 · Asās al-Balāgha 21568 ·
al-Mufradāt 23636 · al-Nihāya 23691 (single-source, re-verify before use).

Lane's Lexicon is **not** on turath. Best machine-readable source is
`github.com/laneslexicon/LexiconDatabase` (`lexicon.sqlite.zip`, 61,636,179 B →
264,806,400 B unzipped), which already carries Perseus Buckwalter, vocalized Unicode
and unvocalized forms side by side. Note Perseus's own XML bodies are **Buckwalter
transliteration, not Unicode Arabic**, and `PerseusDL/ArabicBetacode` will *not* decode
them (different scheme).

## Licensing — unresolved

- **turath.io publishes no terms of use.** Fetching for personal use is what this repo
  does. Redistributing the corpus inside a shipped mobile binary is a separate,
  unanswered question — resolve with the maintainer (`github.com/ragaeeb`,
  `nuqayah.com`) before freezing any offline pack format. Keeping packs
  *client-fetched from turath at runtime* is a materially different posture and costs
  nothing to preserve as an option.
- **Lane via laneslexicon is GPL-3.0**, plus an inherited Perseus availability clause
  requiring credit, an intact availability statement, and offering modifications back
  to Perseus. There is no Creative Commons grant for Lane.
- **CAMeL Tools' `calima-msa-r13` is GPL-2.0**, as is Arramooz. This is why the offline
  root index should be derived from our own parsed corpus rather than exported from
  CAMeL — it avoids the question entirely and yields better-targeted data.
