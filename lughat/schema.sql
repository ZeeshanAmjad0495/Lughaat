-- Lughat corpus schema.
--
-- Two rules govern everything here:
--   1. Original text is stored unchanged. `entries.body` keeps its diacritics.
--   2. Matching happens only against normalized columns, which live in the FTS table.
--
-- Why the body is normalized for indexing rather than relying on the tokenizer:
-- SQLite's `unicode61 remove_diacritics` does nothing for Arabic. Harakat are treated
-- as token *separators*, so `كَتَبَ` indexes as three single-letter tokens under
-- remove_diacritics 0, 1 and 2 alike. Vocalized text is simply not searchable, and no
-- tokenizer option fixes it. Verified identical across SQLite 3.50.3, 3.51.3 and 3.53.0.

CREATE TABLE IF NOT EXISTS dictionaries (
    id          INTEGER PRIMARY KEY,
    slug        TEXT NOT NULL UNIQUE,
    title_ar    TEXT NOT NULL,
    title_en    TEXT NOT NULL,
    author      TEXT NOT NULL,
    died_hijri  INTEGER,              -- results are ordered by this
    language    TEXT NOT NULL DEFAULT 'ar',
    book_id     INTEGER,              -- turath/Shamela id; NULL for non-turath sources
    source      TEXT                  -- provenance label, e.g. 'turath:books-v3'
);

CREATE TABLE IF NOT EXISTS entries (
    id            INTEGER PRIMARY KEY,
    dict_id       INTEGER NOT NULL REFERENCES dictionaries(id),
    root          TEXT NOT NULL,      -- normalized, despaced
    headword      TEXT NOT NULL,      -- as printed
    headword_norm TEXT NOT NULL,
    -- Stored verbatim: nothing is stripped. (The upstream text is unevenly vocalized,
    -- so "diacritics preserved" would overclaim -- we preserve what the source has.)
    body          TEXT NOT NULL CHECK (length(body) > 0),
    vol           TEXT,
    page          INTEGER,            -- printed page; nullable in the source
    logical_page  INTEGER NOT NULL,   -- 1-based pages[] index: the stable citation anchor
    breadcrumb    TEXT
);

CREATE INDEX IF NOT EXISTS idx_entries_root ON entries(root, dict_id);
CREATE INDEX IF NOT EXISTS idx_entries_headword ON entries(headword_norm);
CREATE INDEX IF NOT EXISTS idx_entries_dict ON entries(dict_id);

-- Printed (vol, page) -> logical page. Deliberately NOT indexes.print_pg_to_pg, which
-- is a lossy first-occurrence map: al-Sihah's printed numbering restarts inside
-- volume 1, collapsing 5,079 entries to 2,544 keys and stranding 2,535 logical pages.
-- Lisan is coincidentally a bijection and would hide the bug in tests.
CREATE TABLE IF NOT EXISTS page_index (
    dict_id      INTEGER NOT NULL REFERENCES dictionaries(id),
    vol          TEXT NOT NULL,
    printed_page INTEGER NOT NULL,
    logical_page INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_page_index ON page_index(dict_id, vol, printed_page);

-- The printed edition's editorial footnotes, kept OUT of entry bodies.
--
-- Inlining them put a modern editor's apparatus inside the lexicographers' text: 51.2%
-- of al-Sihah entries and 28.2% of Lisan's carried a footnote block, it severed
-- sentences mid-quotation, and because an entry starting low on a page inherits the
-- notes of entries above it, 31.1% of blocks were attached to the wrong root. Indexing
-- them made al-Zamakhshari (d. 538 AH) a search hit inside al-Jawhari (d. 393 AH).
--
-- Attribution is per PAGE because that is all the source supports: the rule marks a
-- page foot, not an entry boundary.
CREATE TABLE IF NOT EXISTS page_notes (
    dict_id      INTEGER NOT NULL REFERENCES dictionaries(id),
    logical_page INTEGER NOT NULL,
    notes        TEXT NOT NULL,
    PRIMARY KEY (dict_id, logical_page)
) WITHOUT ROWID;

-- rowid is kept equal to entries.id so MATCH results join without a lookup table.
CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
    root,
    headword_norm,
    body_norm,
    tokenize = 'unicode61'
);

-- `complete` distinguishes a translation that rendered the whole entry from one that
-- stopped early. Without it, a truncated article was stored under a primary key that
-- is never regenerated, so a single interrupted run made the entry permanently wrong
-- with nothing to detect it by.
CREATE TABLE IF NOT EXISTS translations (
    entry_id   INTEGER NOT NULL REFERENCES entries(id),
    lang       TEXT NOT NULL CHECK (lang IN ('en', 'ur')),
    model      TEXT NOT NULL,
    text       TEXT NOT NULL,
    complete   INTEGER NOT NULL DEFAULT 1 CHECK (complete IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    PRIMARY KEY (entry_id, lang)
) WITHOUT ROWID;
