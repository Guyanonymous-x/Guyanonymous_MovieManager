"""The local catalog: one SQLite file built for fast searching.

Jellyfin stays the source of truth for media; this is a searchable mirror
plus the user's own data (custom fields, review notes). Rows are never
deleted because a drive is switched off: files on an unreachable drive are
marked ``offline`` and keep everything.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_VERSION = 1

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

CREATE VIRTUAL TABLE IF NOT EXISTS titles_fts USING fts5(
    name, original_title, people, terms, file,
    tokenize = 'unicode61 remove_diacritics 2'
);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(path), timeout=30, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    con.execute("PRAGMA synchronous = NORMAL")
    con.execute("PRAGMA cache_size = -65536")
    con.execute("INSERT OR IGNORE INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
    return con


def get_meta(con, key, default=None):
    r = con.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return r[0] if r else default


def set_meta(con, key, value):
    con.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, str(value)))
