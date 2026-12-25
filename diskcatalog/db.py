"""SQLite catalogue storage.

One catalogue = one SQLite file. Everything needed to browse and search a
volume lives here, so the physical disk does not need to be connected.
"""
from __future__ import annotations

import os
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

SCHEMA_VERSION = 2

KIND_FILE = 0
KIND_DIR = 1
KIND_LINK = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

-- A "volume" is one scanned root: usually a whole disk/partition, but it can
-- also be a folder inside one.
CREATE TABLE IF NOT EXISTS volumes (
    id           INTEGER PRIMARY KEY,
    name         TEXT NOT NULL,          -- user-visible name, editable
    uuid         TEXT,                   -- filesystem UUID (identifies the disk)
    label        TEXT,                   -- filesystem label
    fstype       TEXT,
    device_model TEXT,
    device_serial TEXT,
    rel_root     TEXT NOT NULL DEFAULT '',  -- scanned folder relative to mount point
    last_mount   TEXT,                   -- where it was mounted at last scan
    capacity     INTEGER,
    free_space   INTEGER,
    file_count   INTEGER DEFAULT 0,
    dir_count    INTEGER DEFAULT 0,
    total_size   INTEGER DEFAULT 0,
    root_id      INTEGER,                -- files.id of the root folder
    added_at     REAL,
    scanned_at   REAL,
    notes        TEXT DEFAULT ''
);

-- Files and folders. Paths are not stored; they are rebuilt from parent_id.
CREATE TABLE IF NOT EXISTS files (
    id        INTEGER PRIMARY KEY,
    volume_id INTEGER NOT NULL REFERENCES volumes(id) ON DELETE CASCADE,
    parent_id INTEGER,                   -- NULL for the volume root
    name      TEXT NOT NULL,
    kind      INTEGER NOT NULL,          -- 0 file, 1 dir, 2 symlink
    size      INTEGER NOT NULL DEFAULT 0,-- for dirs: total size of contents
    mtime     REAL,
    ext       TEXT
);
CREATE INDEX IF NOT EXISTS idx_files_parent ON files(parent_id);
CREATE INDEX IF NOT EXISTS idx_files_volume ON files(volume_id);
CREATE INDEX IF NOT EXISTS idx_files_size   ON files(size);

-- Trigram index: case-insensitive substring search on file names.
CREATE VIRTUAL TABLE IF NOT EXISTS files_fts USING fts5(
    name, tokenize = 'trigram case_sensitive 0'
);

-- Information about a file or folder that must survive rescans (rescans
-- rebuild `files`). Linked by its path inside the volume; file_id points at
-- the current files row and is refreshed by every scan (NULL if it vanished).
CREATE TABLE IF NOT EXISTS media (
    id            INTEGER PRIMARY KEY,
    volume_id     INTEGER NOT NULL REFERENCES volumes(id) ON DELETE CASCADE,
    rel_path      TEXT NOT NULL,
    file_id       INTEGER,
    title         TEXT,
    year          INTEGER,
    tmdb_id       INTEGER,
    rating        REAL,
    overview      TEXT,
    poster_path   TEXT,
    lookup_status TEXT,      -- matched / uncertain / nomatch / skipped / error
    candidates    TEXT,      -- JSON list of possible matches when uncertain
    looked_up_at  REAL,
    manual_genres INTEGER NOT NULL DEFAULT 0,  -- 1: user-chosen genres override others
    UNIQUE(volume_id, rel_path)
);
CREATE INDEX IF NOT EXISTS idx_media_file ON media(file_id);

CREATE TABLE IF NOT EXISTS genres (
    id   INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE
);

CREATE TABLE IF NOT EXISTS media_genres (
    media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    genre_id INTEGER NOT NULL REFERENCES genres(id) ON DELETE CASCADE,
    source   TEXT NOT NULL,  -- 'manual' or 'tmdb'
    PRIMARY KEY (media_id, genre_id, source)
);

-- The genres that count: the user's own choice if they made one, otherwise
-- what was looked up.
CREATE VIEW IF NOT EXISTS effective_genres AS
    SELECT mg.media_id, m.file_id, g.id AS genre_id, g.name
    FROM media_genres mg
    JOIN media m  ON m.id = mg.media_id
    JOIN genres g ON g.id = mg.genre_id
    WHERE (m.manual_genres = 1 AND mg.source = 'manual')
       OR (m.manual_genres = 0 AND mg.source <> 'manual');
"""

# TMDb's movie genres, so the genre editor has a sensible list from the start.
DEFAULT_GENRES = (
    "Action", "Adventure", "Animation", "Comedy", "Crime", "Documentary", "Drama",
    "Family", "Fantasy", "History", "Horror", "Music", "Mystery", "Romance",
    "Science Fiction", "TV Movie", "Thriller", "War", "Western",
)

# macOS leaves these on disks it touches; they are not real files.
JUNK_SQL = "(f.name NOT LIKE '.\\_%' ESCAPE '\\' AND f.name <> '.DS_Store')"


def default_db_path() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return Path(base) / "diskcatalog" / "catalog.db"


def connect(path: str | os.PathLike) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(SCHEMA)
    con.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES('schema_version', ?)",
        (str(SCHEMA_VERSION),),
    )
    con.executemany("INSERT OR IGNORE INTO genres(name) VALUES(?)",
                    [(g,) for g in DEFAULT_GENRES])
    con.commit()
    return con


@dataclass
class SearchFilters:
    volume_id: int | None = None
    kind: int | None = None          # KIND_FILE / KIND_DIR / None = any
    min_size: int | None = None
    max_size: int | None = None
    extensions: tuple[str, ...] = ()  # lower-case, without dot
    genres: tuple[str, ...] = ()     # every one must match (prefix, any case)
    hide_junk: bool = True
    limit: int = 5000


class Catalog:
    """Read-side helper used by the GUI and CLI."""

    def __init__(self, path: str | os.PathLike):
        self.path = Path(path)
        self.con = connect(self.path)
        self._path_cache: dict[int, str] = {}
        self.hide_junk = True

    def close(self):
        self.con.close()

    # ---------------------------------------------------------------- volumes
    def volumes(self) -> list[sqlite3.Row]:
        return self.con.execute("SELECT * FROM volumes ORDER BY name COLLATE NOCASE").fetchall()

    def volume(self, volume_id: int) -> sqlite3.Row | None:
        return self.con.execute("SELECT * FROM volumes WHERE id=?", (volume_id,)).fetchone()

    def rename_volume(self, volume_id: int, name: str):
        self.con.execute("UPDATE volumes SET name=? WHERE id=?", (name, volume_id))
        self.con.commit()

    def set_notes(self, volume_id: int, notes: str):
        self.con.execute("UPDATE volumes SET notes=? WHERE id=?", (notes, volume_id))
        self.con.commit()

    def delete_volume(self, volume_id: int):
        with self.con:
            self.con.execute(
                "DELETE FROM files_fts WHERE rowid IN (SELECT id FROM files WHERE volume_id=?)",
                (volume_id,),
            )
            self.con.execute("DELETE FROM media WHERE volume_id=?", (volume_id,))
            self.con.execute("DELETE FROM files WHERE volume_id=?", (volume_id,))
            self.con.execute("DELETE FROM volumes WHERE id=?", (volume_id,))
        self._path_cache.clear()

    def stats(self) -> tuple[int, int, int]:
        r = self.con.execute(
            "SELECT COUNT(*), COALESCE(SUM(file_count),0), COALESCE(SUM(total_size),0) FROM volumes"
        ).fetchone()
        return r[0], r[1], r[2]

    # --------------------------------------------------------------- browsing
    def children(self, parent_id: int, dirs_only: bool = False) -> list[sqlite3.Row]:
        sql = "SELECT * FROM files f WHERE parent_id=?"
        if dirs_only:
            sql += " AND kind=1"
        if self.hide_junk:
            sql += " AND " + JUNK_SQL
        sql += " ORDER BY kind<>1, name COLLATE NOCASE"
        return self.con.execute(sql, (parent_id,)).fetchall()

    def has_subdirs(self, dir_id: int) -> bool:
        return self.con.execute(
            "SELECT 1 FROM files WHERE parent_id=? AND kind=1 LIMIT 1", (dir_id,)
        ).fetchone() is not None

    def entry(self, file_id: int) -> sqlite3.Row | None:
        return self.con.execute("SELECT * FROM files WHERE id=?", (file_id,)).fetchone()

    def dir_path(self, dir_id: int | None) -> str:
        """Path of a folder relative to its volume root, e.g. 'Photos/2023'."""
        if dir_id is None:
            return ""
        if dir_id in self._path_cache:
            return self._path_cache[dir_id]
        row = self.con.execute("SELECT parent_id, name FROM files WHERE id=?", (dir_id,)).fetchone()
        if row is None or row["parent_id"] is None:  # volume root
            path = ""
        else:
            parent = self.dir_path(row["parent_id"])
            path = f"{parent}/{row['name']}" if parent else row["name"]
        self._path_cache[dir_id] = path
        return path

    def entry_path(self, row: sqlite3.Row) -> str:
        if row["parent_id"] is None:
            return ""
        parent = self.dir_path(row["parent_id"])
        return f"{parent}/{row['name']}" if parent else row["name"]

    def ancestors(self, file_id: int) -> list[int]:
        """Ids from the volume root down to file_id (inclusive)."""
        chain = []
        cur = file_id
        while cur is not None:
            chain.append(cur)
            r = self.con.execute("SELECT parent_id FROM files WHERE id=?", (cur,)).fetchone()
            cur = r["parent_id"] if r else None
        return list(reversed(chain))

    # ---------------------------------------------------------------- search
    def search(self, text: str, f: SearchFilters | None = None) -> list[sqlite3.Row]:
        """Search names. Every whitespace-separated term must appear in the name
        (case-insensitive substring). Quote a phrase to keep spaces in it."""
        f = f or SearchFilters()
        terms, exts, genres = [], list(f.extensions), list(f.genres)
        for t in _split_terms(text):
            low = t.lower()
            if low.startswith("genre:") and len(low) > 6:   # genre:horror
                genres.append(t[6:])
            elif low.startswith("ext:"):          # ext:mkv,mp4
                exts += [e.strip(". ") for e in low[4:].split(",") if e.strip(". ")]
            elif low.startswith("*.") and "*" not in low[2:] and len(low) > 2:  # *.mkv
                exts.append(low[2:])
            else:
                terms.append(t.strip("*") if t.strip("*") else t)
        f = SearchFilters(**{**f.__dict__, "extensions": tuple(exts), "genres": tuple(genres)})
        where, params = [], []
        join_fts = False
        fts_terms = [t for t in terms if len(t) >= 3]
        short_terms = [t for t in terms if len(t) < 3]
        if fts_terms:
            join_fts = True
            where.append("files_fts MATCH ?")
            params.append(" AND ".join('"' + t.replace('"', '""') + '"' for t in fts_terms))
        for t in short_terms:  # trigram can't index <3 chars; fall back to LIKE
            where.append("f.name LIKE ? ESCAPE '\\'")
            params.append("%" + _like_escape(t) + "%")
        if f.volume_id is not None:
            where.append("f.volume_id=?")
            params.append(f.volume_id)
        if f.kind is not None:
            where.append("f.kind=?")
            params.append(f.kind)
        if f.min_size is not None:
            where.append("f.size>=?")
            params.append(f.min_size)
        if f.max_size is not None:
            where.append("f.size<=?")
            params.append(f.max_size)
        if f.extensions:
            where.append("f.ext IN (%s)" % ",".join("?" * len(f.extensions)))
            params.extend(f.extensions)
        for g in f.genres:
            where.append("f.id IN (SELECT file_id FROM effective_genres "
                         "WHERE name LIKE ? ESCAPE '\\')")
            params.append(_like_escape(g) + "%")
        if f.hide_junk:
            where.append(JUNK_SQL)
        where.append("f.parent_id IS NOT NULL")  # hide volume roots
        sql = "SELECT f.* FROM files f"
        if join_fts:
            sql += " JOIN files_fts ON files_fts.rowid = f.id"
        sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY f.name COLLATE NOCASE LIMIT ?"
        params.append(f.limit)
        return self.con.execute(sql, params).fetchall()


    # ----------------------------------------------------------- media/genres
    def all_genres(self) -> list[str]:
        return [r[0] for r in self.con.execute(
            "SELECT name FROM genres ORDER BY name COLLATE NOCASE")]

    def used_genres(self) -> list[tuple[str, int]]:
        """Genres in use, with how many files have them."""
        return [(r[0], r[1]) for r in self.con.execute(
            "SELECT name, COUNT(DISTINCT file_id) FROM effective_genres "
            "WHERE file_id IS NOT NULL GROUP BY genre_id ORDER BY name COLLATE NOCASE")]

    def genres_for_files(self, file_ids) -> dict[int, list[str]]:
        out: dict[int, list[str]] = {}
        ids = list(file_ids)
        for i in range(0, len(ids), 900):
            chunk = ids[i:i + 900]
            for fid, name in self.con.execute(
                    "SELECT file_id, name FROM effective_genres WHERE file_id IN (%s) "
                    "ORDER BY name COLLATE NOCASE" % ",".join("?" * len(chunk)), chunk):
                out.setdefault(fid, []).append(name)
        return out

    def media_for_file(self, row, create: bool = False) -> sqlite3.Row | None:
        m = self.con.execute("SELECT * FROM media WHERE file_id=?", (row["id"],)).fetchone()
        if m or not create:
            return m
        self.con.execute(
            "INSERT INTO media(volume_id, rel_path, file_id) VALUES(?,?,?) "
            "ON CONFLICT(volume_id, rel_path) DO UPDATE SET file_id=excluded.file_id",
            (row["volume_id"], self.entry_path(row), row["id"]))
        self.con.commit()
        return self.con.execute("SELECT * FROM media WHERE file_id=?", (row["id"],)).fetchone()

    def effective_genres(self, media_id: int) -> list[str]:
        return [r[0] for r in self.con.execute(
            "SELECT name FROM effective_genres WHERE media_id=? ORDER BY name COLLATE NOCASE",
            (media_id,))]

    def genre_id(self, name: str) -> int:
        name = name.strip()
        self.con.execute("INSERT OR IGNORE INTO genres(name) VALUES(?)", (name,))
        return self.con.execute("SELECT id FROM genres WHERE name=?", (name,)).fetchone()[0]

    def set_manual_genres(self, row, names: list[str]):
        """The user's own genre choice for one file; overrides looked-up genres."""
        m = self.media_for_file(row, create=True)
        with self.con:
            self.con.execute("DELETE FROM media_genres WHERE media_id=? AND source='manual'",
                             (m["id"],))
            for n in names:
                self.con.execute(
                    "INSERT OR IGNORE INTO media_genres(media_id, genre_id, source) "
                    "VALUES(?,?,'manual')", (m["id"], self.genre_id(n)))
            self.con.execute("UPDATE media SET manual_genres=1 WHERE id=?", (m["id"],))

    def reset_manual_genres(self, row):
        """Forget the user's choice and go back to looked-up genres."""
        m = self.media_for_file(row)
        if m:
            with self.con:
                self.con.execute(
                    "DELETE FROM media_genres WHERE media_id=? AND source='manual'", (m["id"],))
                self.con.execute("UPDATE media SET manual_genres=0 WHERE id=?", (m["id"],))


def _split_terms(text: str) -> list[str]:
    terms, buf, quoted = [], [], False
    for ch in text:
        if ch == '"':
            quoted = not quoted
            continue
        if ch.isspace() and not quoted:
            if buf:
                terms.append("".join(buf))
                buf = []
        else:
            buf.append(ch)
    if buf:
        terms.append("".join(buf))
    return terms


def _like_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def now() -> float:
    return time.time()
