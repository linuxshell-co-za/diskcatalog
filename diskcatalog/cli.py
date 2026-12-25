"""Command-line interface: handy for scripting and for headless machines."""
from __future__ import annotations

import argparse
import sys

from . import db
from .scanner import scan
from .util import human_size, fmt_time
from .volumes import current_location, list_mounts, mounted_uuids


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="diskcatalog", description="Offline disk catalogue")
    p.add_argument("--db", default=str(db.default_db_path()), help="catalogue file")
    sub = p.add_subparsers(dest="cmd")

    s = sub.add_parser("scan", help="scan a mounted disk or folder")
    s.add_argument("path")
    s.add_argument("--name")

    q = sub.add_parser("search", help="search file names across all volumes")
    q.add_argument("terms", nargs="+")
    q.add_argument("--volume", type=int)
    q.add_argument("--limit", type=int, default=200)

    lk = sub.add_parser("lookup", help="identify movies on TMDb (needs an API key in "
                                       "Settings or the TMDB_API_KEY variable)")
    lk.add_argument("--volume", type=int, help="only this volume (default: all)")
    lk.add_argument("--redo", action="store_true", help="also redo files already looked up")

    sub.add_parser("genres", help="list genres in use")
    sub.add_parser("volumes", help="list catalogued volumes")
    sub.add_parser("mounts", help="list mounted filesystems that can be scanned")
    sub.add_parser("gui", help="start the graphical interface (default)")

    a = p.parse_args(argv)
    if a.cmd in (None, "gui"):
        from .gui import run
        return run(a.db)

    if a.cmd == "mounts":
        for m in list_mounts():
            print(f"{m.target:30} {m.fstype:8} {human_size(m.size):>10}  "
                  f"{m.label or '':16} {m.uuid or '-'}{'  [removable]' if m.removable else ''}")
        return 0

    if a.cmd == "scan":
        def prog(n, path):
            sys.stderr.write(f"\r{n:>10,} entries  {path[-60:]:60}")
            sys.stderr.flush()
        vid = scan(a.db, a.path, name=a.name, progress=prog)
        sys.stderr.write("\n")
        cat = db.Catalog(a.db)
        v = cat.volume(vid)
        print(f"Volume #{vid} '{v['name']}': {v['file_count']:,} files, "
              f"{v['dir_count']:,} folders, {human_size(v['total_size'])}")
        return 0

    if a.cmd == "lookup":
        from . import media
        cfg = media.load_config()
        try:
            client = media.TMDb(cfg.get("tmdb_api_key", ""), cfg["tmdb_language"])
            st = media.lookup(a.db, client, volume_id=a.volume, redo=a.redo, progress=lambda i, n, name:
                              sys.stderr.write(f"\r{i:>5}/{n}  {name[:60]:60}"))
        except media.TMDbError as e:
            print(f"\nerror: {e}", file=sys.stderr)
            return 1
        sys.stderr.write("\n")
        print(f"{st['matched']} identified, {st['uncertain']} need checking (use the GUI: "
              f"Movies > Review Matches), {st['nomatch']} not found, "
              f"{st['skipped']} TV episodes skipped")
        return 0

    cat = db.Catalog(a.db)
    if a.cmd == "genres":
        for name, n in cat.used_genres():
            print(f"{n:>6}  {name}")
        return 0
    if a.cmd == "volumes":
        uuids = mounted_uuids()
        for v in cat.volumes():
            online = "online " if current_location(v, uuids) else "offline"
            print(f"#{v['id']:<4} {online} {v['name']:24} {v['file_count']:>10,} files "
                  f"{human_size(v['total_size']):>10}  scanned {fmt_time(v['scanned_at'])}")
        return 0

    if a.cmd == "search":
        vols = {v["id"]: v["name"] for v in cat.volumes()}
        rows = cat.search(" ".join(a.terms), db.SearchFilters(volume_id=a.volume, limit=a.limit))
        for r in rows:
            kind = "/" if r["kind"] == db.KIND_DIR else ""
            print(f"[{vols.get(r['volume_id'], '?')}] {cat.entry_path(r)}{kind}"
                  f"  ({human_size(r['size'])})")
        print(f"-- {len(rows)} result(s)", file=sys.stderr)
        return 0
    return 1
