"""Movie identification: work out title/year from file names and look the
movie up on TMDb (The Movie Database) to get genres, rating and plot.

Only the parsed title and year are sent to TMDb; nothing else leaves the
machine. Results are stored in the catalogue, so they stay searchable offline.
"""
from __future__ import annotations

import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable

from . import __version__, db

VIDEO_EXTS = {
    "mkv", "mp4", "m4v", "avi", "mov", "wmv", "mpg", "mpeg", "ts", "m2ts", "webm",
    "flv", "divx", "ogm", "vob", "3gp",
}
MIN_VIDEO_SIZE = 30 * 1024 * 1024  # smaller files are trailers, samples, junk

# guessit occasionally reads numbers in titles as episodes ("310 to Yuma" -> 3x10),
# so only believe "episode" when the name has an unmistakable episode marker.
_EPISODE_RE = re.compile(
    r"(?i)(?:\bS\d{1,2}[ ._-]?E\d{1,3}\b)|(?:\b\d{1,2}x\d{2,3}\b)|(?:\bseason[ ._-]?\d)"
    r"|(?:\bepisode[ ._-]?\d)")


# ------------------------------------------------------------------- config
def config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return Path(base) / "diskcatalog" / "config.json"


def load_config() -> dict:
    try:
        cfg = json.loads(config_path().read_text())
    except (OSError, ValueError):
        cfg = {}
    if os.environ.get("TMDB_API_KEY"):
        cfg["tmdb_api_key"] = os.environ["TMDB_API_KEY"]
    cfg.setdefault("tmdb_language", "en-US")
    return cfg


def save_config(cfg: dict):
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2))
    os.chmod(tmp, 0o600)  # holds the API key
    tmp.replace(p)


# ------------------------------------------------------------------ parsing
def is_video(row) -> bool:
    name = row["name"]
    return (row["kind"] == db.KIND_FILE and (row["ext"] or "") in VIDEO_EXTS
            and not name.startswith("._")
            and (row["size"] or 0) >= MIN_VIDEO_SIZE
            and not re.search(r"(?i)\bsample\b", name))


def parse_name(name: str, parent: str | None = None) -> dict:
    """{'type': 'movie'|'episode', 'title': str|None, 'year': int|None}"""
    if _EPISODE_RE.search(name):
        return {"type": "episode", "title": None, "year": None}
    from guessit import guessit  # imported lazily: it takes a moment to load

    g = guessit(name, {"type": "movie"})
    title, year = g.get("title"), g.get("year")
    if isinstance(title, list):
        title = " ".join(title)
    if parent and not year:
        # "Movie Name (2019)/movie.mkv": the folder often has the better name.
        gp = guessit(parent, {"type": "movie"})
        if gp.get("year") and gp.get("title"):
            if not title or len(str(title)) < 3 or _similar(title, gp["title"]) > 0.6:
                title, year = gp["title"], gp["year"]
    return {"type": "movie", "title": str(title) if title else None,
            "year": int(year) if isinstance(year, int) else None}


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = s.replace("&", "and")
    return re.sub(r"[^a-z0-9]", "", s)


def _similar(a: str, b: str) -> float:
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


# --------------------------------------------------------------------- TMDb
class TMDbError(Exception):
    pass


class TMDb:
    BASE = "https://api.themoviedb.org/3"
    IMAGE_BASE = "https://image.tmdb.org/t/p/"

    def __init__(self, api_key: str, language: str = "en-US"):
        if not api_key:
            raise TMDbError("No TMDb API key set. Add one in Settings.")
        self.key = api_key.strip()
        self.language = language
        self._genres: dict[int, str] | None = None

    def _get(self, path: str, **params) -> dict:
        headers = {"Accept": "application/json", "User-Agent": f"diskcatalog/{__version__}"}
        if self.key.startswith("eyJ"):  # v4 "API Read Access Token"
            headers["Authorization"] = f"Bearer {self.key}"
        else:                           # v3 "API Key"
            params["api_key"] = self.key
        params.setdefault("language", self.language)
        url = f"{self.BASE}{path}?{urllib.parse.urlencode(params)}"
        for attempt in range(4):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers),
                                            timeout=20) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < 3:  # rate limited: wait and retry
                    time.sleep(float(e.headers.get("Retry-After") or 2))
                    continue
                if e.code == 401:
                    raise TMDbError("TMDb rejected the API key. Check it in Settings.") from None
                raise TMDbError(f"TMDb error {e.code}: {e.reason}") from None
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                if attempt < 2:
                    time.sleep(1.5)
                    continue
                raise TMDbError(f"Could not reach TMDb: {getattr(e, 'reason', e)}") from None
        raise TMDbError("TMDb is rate-limiting requests; try again later.")

    def genre_map(self) -> dict[int, str]:
        if self._genres is None:
            data = self._get("/genre/movie/list")
            self._genres = {g["id"]: g["name"] for g in data.get("genres", [])}
        return self._genres

    def search(self, title: str, year: int | None = None) -> list[dict]:
        params = {"query": title, "include_adult": "false"}
        results = []
        if year:
            results = self._get("/search/movie", primary_release_year=year, **params)["results"]
            if not results:  # release year can differ per country; widen the search
                results = self._get("/search/movie", year=year, **params)["results"]
        if not results:
            results = self._get("/search/movie", **params)["results"]
        keep = ("id", "title", "original_title", "release_date", "genre_ids",
                "vote_average", "overview", "poster_path", "popularity")
        return [{k: r.get(k) for k in keep} for r in results[:10]]


def _year_of(c: dict) -> int | None:
    d = c.get("release_date") or ""
    return int(d[:4]) if d[:4].isdigit() else None


def score(c: dict, title: str, year: int | None) -> float:
    sim = max(_similar(title, c.get("title") or ""), _similar(title, c.get("original_title") or ""))
    s = sim
    cy = _year_of(c)
    if year and cy:
        diff = abs(cy - year)
        s += 0.3 if diff == 0 else 0.15 if diff == 1 else -0.3
    return s


def choose(cands: list[dict], title: str, year: int | None) -> tuple[dict | None, list[dict]]:
    """Return (confident match or None, candidates ranked best first)."""
    if not cands:
        return None, []
    ranked = sorted(cands, key=lambda c: (score(c, title, year), c.get("popularity") or 0),
                    reverse=True)
    best = ranked[0]
    sim = max(_similar(title, best.get("title") or ""),
              _similar(title, best.get("original_title") or ""))
    by = _year_of(best)
    if year and by and abs(by - year) <= 1 and sim >= 0.8:
        return best, ranked
    if not year and sim >= 0.95:
        # Without a year, only accept if no other candidate is an equally good title match.
        rivals = [c for c in ranked[1:] if max(_similar(title, c.get("title") or ""),
                                               _similar(title, c.get("original_title") or "")) >= 0.95]
        if not rivals:
            return best, ranked
    return None, ranked


# ------------------------------------------------------------ storing results
def _ensure_media(con, file_row, rel_path: str) -> int:
    con.execute(
        "INSERT INTO media(volume_id, rel_path, file_id) VALUES(?,?,?) "
        "ON CONFLICT(volume_id, rel_path) DO UPDATE SET file_id=excluded.file_id",
        (file_row["volume_id"], rel_path, file_row["id"]))
    return con.execute("SELECT id FROM media WHERE volume_id=? AND rel_path=?",
                       (file_row["volume_id"], rel_path)).fetchone()[0]


def apply_match(con, media_id: int, c: dict, genre_map: dict[int, str]):
    con.execute(
        "UPDATE media SET title=?, year=?, tmdb_id=?, rating=?, overview=?, poster_path=?, "
        "lookup_status='matched', candidates=NULL, looked_up_at=? WHERE id=?",
        (c.get("title"), _year_of(c), c.get("id"), c.get("vote_average"), c.get("overview"),
         c.get("poster_path"), db.now(), media_id))
    con.execute("DELETE FROM media_genres WHERE media_id=? AND source='tmdb'", (media_id,))
    for gid in c.get("genre_ids") or []:
        name = genre_map.get(gid)
        if not name:
            continue
        con.execute("INSERT OR IGNORE INTO genres(name) VALUES(?)", (name,))
        g = con.execute("SELECT id FROM genres WHERE name=?", (name,)).fetchone()[0]
        con.execute("INSERT OR IGNORE INTO media_genres(media_id, genre_id, source) "
                    "VALUES(?,?,'tmdb')", (media_id, g))


def set_status(con, media_id: int, status: str, candidates: list[dict] | None = None):
    con.execute("UPDATE media SET lookup_status=?, candidates=?, looked_up_at=? WHERE id=?",
                (status, json.dumps(candidates[:6]) if candidates else None, db.now(), media_id))


def lookup(
    db_path: str,
    client: TMDb,
    *,
    volume_id: int | None = None,
    file_ids: list[int] | None = None,
    redo: bool = False,
    progress: Callable[[int, int, str], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> dict:
    """Identify movies among the given files (or every video on a volume).

    Without `redo`, files already handled (matched, uncertain, skipped, no match)
    are left alone, so running it again only processes new files."""
    cat = db.Catalog(db_path)
    con = cat.con
    try:
        if file_ids is not None:
            rows = [r for r in (cat.entry(i) for i in file_ids) if r and is_video(r)]
            redo = True
        else:
            q = "SELECT * FROM files f WHERE kind=0 AND ext IN (%s)" % ",".join(
                "?" * len(VIDEO_EXTS))
            params: list = list(VIDEO_EXTS)
            if volume_id is not None:
                q += " AND volume_id=?"
                params.append(volume_id)
            rows = [r for r in con.execute(q, params) if is_video(r)]
        if not redo:
            done = {r[0] for r in con.execute(
                "SELECT file_id FROM media WHERE file_id IS NOT NULL AND lookup_status IS NOT NULL "
                "AND lookup_status <> 'error'")}
            rows = [r for r in rows if r["id"] not in done]

        stats = {"matched": 0, "uncertain": 0, "nomatch": 0, "skipped": 0, "error": 0,
                 "total": len(rows)}
        if not rows:
            return stats
        genre_map = client.genre_map()
        cache: dict[tuple, list[dict]] = {}
        for i, r in enumerate(rows):
            if cancelled and cancelled():
                break
            if progress:
                progress(i, len(rows), r["name"])
            rel = cat.entry_path(r)
            parent = cat.entry(r["parent_id"]) if r["parent_id"] else None
            parent_name = parent["name"] if parent and parent["parent_id"] else None
            info = parse_name(r["name"], parent_name)
            media_id = _ensure_media(con, r, rel)
            if info["type"] == "episode":
                set_status(con, media_id, "skipped")
                stats["skipped"] += 1
            elif not info["title"]:
                set_status(con, media_id, "nomatch")
                stats["nomatch"] += 1
            else:
                key = (info["title"].lower(), info["year"])
                try:
                    if key not in cache:
                        cache[key] = client.search(info["title"], info["year"])
                except TMDbError:
                    set_status(con, media_id, "error")
                    stats["error"] += 1
                    con.commit()
                    raise
                match, ranked = choose(cache[key], info["title"], info["year"])
                if match:
                    apply_match(con, media_id, match, genre_map)
                    stats["matched"] += 1
                elif ranked:
                    set_status(con, media_id, "uncertain", ranked)
                    stats["uncertain"] += 1
                else:
                    set_status(con, media_id, "nomatch")
                    stats["nomatch"] += 1
            if i % 20 == 0:
                con.commit()
        con.commit()
        if progress:
            progress(len(rows), len(rows), "")
        return stats
    finally:
        cat.close()


def guess_query(cat: db.Catalog, row) -> tuple[str, int | None]:
    """Search text to pre-fill when the user identifies a file by hand."""
    parent = cat.entry(row["parent_id"]) if row["parent_id"] else None
    info = parse_name(row["name"], parent["name"] if parent and parent["parent_id"] else None)
    if info["type"] == "episode" or not info["title"]:
        return os.path.splitext(row["name"])[0], None
    return info["title"], info["year"]
