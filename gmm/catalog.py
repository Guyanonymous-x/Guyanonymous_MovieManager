"""The local catalog: one SQLite file built for fast searching.

Jellyfin stays the source of truth for media; this is a searchable mirror
plus the user's own data (custom fields, review notes). Rows are never
deleted because a drive is switched off: files on an unreachable drive are
marked ``offline`` and keep everything.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_VERSION = 2

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

-- One row per Jellyfin item (a video file, or one part of a multi-file film).
CREATE TABLE IF NOT EXISTS titles (
    id              INTEGER PRIMARY KEY,
    jf_id           TEXT UNIQUE NOT NULL,      -- Jellyfin item id (32 hex)
    kind            TEXT NOT NULL,             -- movie | episode | extra
    extra_type      TEXT,
    name            TEXT NOT NULL,             -- Jellyfin's title
    sort_name       TEXT,
    original_title  TEXT,
    year            INTEGER,
    premiere_date   TEXT,
    runtime_min     REAL,
    overview        TEXT,
    official_rating TEXT,
    community_rating REAL,
    critic_rating   REAL,
    imdb_id         TEXT,
    tmdb_id         TEXT,
    tmdb_collection TEXT,
    played          INTEGER,                   -- watched by the main account
    date_added      TEXT,
    date_saved      TEXT,
    image_path      TEXT,                      -- Jellyfin's local poster file, if any
    -- file
    path            TEXT NOT NULL,
    drive           TEXT,                      -- "H:\\"
    folder          TEXT,
    file_name       TEXT,
    size_bytes      INTEGER,
    width           INTEGER,
    height          INTEGER,
    resolution      TEXT,                      -- from the real picture size
    video_codec     TEXT,
    hdr             TEXT,
    audio_channels  INTEGER,
    audio_langs     TEXT,                      -- " eng fre "  (space-wrapped for LIKE)
    sub_langs       TEXT,
    has_subtitles   INTEGER,
    -- parsed from the folder/file names
    p_title         TEXT,
    p_year          INTEGER,
    p_series        TEXT,
    p_series_number INTEGER,
    p_order_prefix  TEXT,
    p_edition       TEXT,
    p_edition_key   TEXT,
    p_resolution    TEXT,
    p_imdb_id       TEXT,
    p_season        INTEGER,
    p_episode       INTEGER,
    p_episode_title TEXT,
    is_3d           INTEGER,
    -- state
    status          TEXT NOT NULL DEFAULT 'online',  -- online | offline | not_in_jellyfin
    last_seen       TEXT,                      -- last sync that found it in Jellyfin with its drive on
    in_library      INTEGER DEFAULT 1,         -- under a current library folder
    review          TEXT,                      -- reasons it needs a look, "; "-separated
    synced_at       TEXT
);
CREATE INDEX IF NOT EXISTS ix_titles_year   ON titles(year);
CREATE INDEX IF NOT EXISTS ix_titles_kind   ON titles(kind);
CREATE INDEX IF NOT EXISTS ix_titles_drive  ON titles(drive);
CREATE INDEX IF NOT EXISTS ix_titles_imdb   ON titles(imdb_id);
CREATE INDEX IF NOT EXISTS ix_titles_sort   ON titles(sort_name);
CREATE INDEX IF NOT EXISTS ix_titles_status ON titles(status);

CREATE TABLE IF NOT EXISTS people (
    id    INTEGER PRIMARY KEY,
    name  TEXT UNIQUE NOT NULL COLLATE NOCASE
);
CREATE TABLE IF NOT EXISTS credits (
    title_id  INTEGER NOT NULL REFERENCES titles(id) ON DELETE CASCADE,
    person_id INTEGER NOT NULL REFERENCES people(id),
    type      TEXT NOT NULL,            -- Actor | Director | Writer | Producer | GuestStar
    role      TEXT,
    ord       INTEGER
);
CREATE INDEX IF NOT EXISTS ix_credits_title  ON credits(title_id);
CREATE INDEX IF NOT EXISTS ix_credits_person ON credits(person_id, type);

-- genre | studio | tag | country
CREATE TABLE IF NOT EXISTS terms (
    id    INTEGER PRIMARY KEY,
    kind  TEXT NOT NULL,
    value TEXT NOT NULL COLLATE NOCASE,
    UNIQUE(kind, value)
);
CREATE TABLE IF NOT EXISTS title_terms (
    title_id INTEGER NOT NULL REFERENCES titles(id) ON DELETE CASCADE,
    term_id  INTEGER NOT NULL REFERENCES terms(id),
    PRIMARY KEY (title_id, term_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_title_terms_term ON title_terms(term_id);

-- The user's own fields (phase 4), kept apart so a re-sync never touches them.
CREATE TABLE IF NOT EXISTS custom_values (
    jf_id TEXT NOT NULL,
    field TEXT NOT NULL,
    value TEXT,
    updated TEXT,
    PRIMARY KEY (jf_id, field)
) WITHOUT ROWID;

-- TMDB collection names, as Jellyfin's box sets know them.
CREATE TABLE IF NOT EXISTS collection_names (
    tmdb_collection TEXT PRIMARY KEY,
    name     TEXT,
    overview TEXT,
    jf_id    TEXT
);

-- Movie sets: TMDB collections and the user's own "(Collection)" folders.
CREATE TABLE IF NOT EXISTS sets (
    id          INTEGER PRIMARY KEY,
    source      TEXT NOT NULL,              -- tmdb | folder
    key         TEXT NOT NULL,              -- TMDB collection id, or normalised folder name
    name        TEXT NOT NULL,
    overview    TEXT,
    owned       INTEGER,                    -- distinct films owned
    total       INTEGER,                    -- films in the set (TMDB), when known
    online      INTEGER,
    poster_jf_id TEXT,
    parts_json  TEXT,                       -- TMDB parts: [{tmdb_id, title, year, poster}]
    fetched_at  TEXT,
    UNIQUE(source, key)
);
CREATE TABLE IF NOT EXISTS set_members (
    set_id   INTEGER NOT NULL REFERENCES sets(id) ON DELETE CASCADE,
    title_id INTEGER NOT NULL REFERENCES titles(id) ON DELETE CASCADE,
    ord      INTEGER,
    PRIMARY KEY (set_id, title_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_set_members_title ON set_members(title_id);

-- TV shows, built from folders and file names (Jellyfin has them as movies).
CREATE TABLE IF NOT EXISTS shows (
    id        INTEGER PRIMARY KEY,
    key       TEXT UNIQUE NOT NULL,
    name      TEXT NOT NULL,
    year      INTEGER,
    folder    TEXT,
    seasons   INTEGER,
    episodes  INTEGER,                      -- distinct episodes owned
    files     INTEGER,
    gaps      INTEGER,                      -- missing numbers inside the seasons owned
    dupes     INTEGER,
    online    INTEGER,
    poster_jf_id TEXT
);

CREATE VIRTUAL TABLE IF NOT EXISTS titles_fts USING fts5(
    name, original_title, people, terms, file,
    tokenize = 'unicode61 remove_diacritics 2'
);
"""


NEW_COLUMNS = {  # added after version 1
    "titles": [("p_episode_end", "INTEGER"), ("show_id", "INTEGER")],
}


def connect(path: str | Path) -> sqlite3.Connection:
    # Several parts of the app (server, sync, TMDB update, renames) may write at once;
    # wait up to two minutes for another writer rather than failing.
    con = sqlite3.connect(str(path), timeout=120, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    for table, cols in NEW_COLUMNS.items():
        have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
        for name, typ in cols:
            if name not in have:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {typ}")
    con.execute("CREATE INDEX IF NOT EXISTS ix_titles_show ON titles(show_id)")
    con.execute("CREATE INDEX IF NOT EXISTS ix_titles_coll ON titles(tmdb_collection)")
    con.execute("PRAGMA synchronous = NORMAL")
    con.execute("PRAGMA cache_size = -65536")
    con.execute("INSERT OR REPLACE INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
    con.commit()      # never leave a write open: it would lock everyone else out
    return con


def get_meta(con, key, default=None):
    r = con.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return r[0] if r else default


def set_meta(con, key, value):
    con.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, str(value)))
