"""Walk a mounted volume and write it into the catalogue."""
from __future__ import annotations

import os
import time
from typing import Callable

from . import db
from .volumes import MountInfo, mount_for_path

BATCH = 5000


class ScanCancelled(Exception):
    pass


def _clean(name: str) -> str:
    """Filenames on Linux are bytes; make undecodable ones storable as UTF-8."""
    try:
        name.encode("utf-8")
        return name
    except UnicodeEncodeError:
        return name.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def find_existing(con, mi: MountInfo | None, rel_root: str, root: str) -> int | None:
    if mi and mi.uuid:
        r = con.execute(
            "SELECT id FROM volumes WHERE uuid=? AND rel_root=?", (mi.uuid, rel_root)
        ).fetchone()
    else:
        r = con.execute(
            "SELECT id FROM volumes WHERE uuid IS NULL AND last_mount=? AND rel_root=?",
            (mi.target if mi else root, rel_root),
        ).fetchone()
    return r[0] if r else None


def scan(
    db_path: str,
    root: str,
    *,
    volume_id: int | None = None,
    name: str | None = None,
    progress: Callable[[int, str], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> int:
    """Scan `root` into the catalogue. Rescans replace the volume's previous
    contents in one transaction, so a cancelled scan leaves the old data intact.
    Returns the volume id."""
    root = os.path.realpath(root)
    if not os.path.isdir(root):
        raise NotADirectoryError(root)

    mi = mount_for_path(root)
    mount_point = mi.target if mi else root
    rel_root = os.path.relpath(root, mount_point)
    if rel_root == ".":
        rel_root = ""

    con = db.connect(db_path)
    try:
        con.execute("BEGIN IMMEDIATE")
        if volume_id is None:
            volume_id = find_existing(con, mi, rel_root, root)

        vol_fields = dict(
            uuid=mi.uuid if mi else None,
            label=mi.label if mi else None,
            fstype=mi.fstype if mi else None,
            device_model=mi.model if mi else None,
            device_serial=mi.serial if mi else None,
            rel_root=rel_root,
            last_mount=mount_point,
            capacity=mi.size if mi else None,
            free_space=mi.avail if mi else None,
        )
        if volume_id is not None:
            con.execute(
                "DELETE FROM files_fts WHERE rowid IN (SELECT id FROM files WHERE volume_id=?)",
                (volume_id,),
            )
            con.execute("DELETE FROM files WHERE volume_id=?", (volume_id,))
            sets = ", ".join(f"{k}=?" for k in vol_fields)
            con.execute(f"UPDATE volumes SET {sets} WHERE id=?", (*vol_fields.values(), volume_id))
            if name:
                con.execute("UPDATE volumes SET name=? WHERE id=?", (name, volume_id))
        else:
            if not name:
                base = os.path.basename(root) if rel_root else None
                name = base or (mi.display if mi else os.path.basename(root)) or root
            cols = ", ".join(["name", "added_at", *vol_fields])
            qs = ", ".join("?" * (len(vol_fields) + 2))
            cur = con.execute(
                f"INSERT INTO volumes({cols}) VALUES({qs})",
                (name, db.now(), *vol_fields.values()),
            )
            volume_id = cur.lastrowid

        next_id = (con.execute("SELECT COALESCE(MAX(id), 0) FROM files").fetchone()[0]) + 1
        # Genres and movie info are kept per path; re-attach them to the new rows.
        media_paths = {r[0] for r in con.execute(
            "SELECT rel_path FROM media WHERE volume_id=?", (volume_id,))}
        con.execute("UPDATE media SET file_id=NULL WHERE volume_id=?", (volume_id,))
        counts = _walk(con, volume_id, root, next_id, progress, cancelled, media_paths)
        con.executemany("UPDATE media SET file_id=? WHERE volume_id=? AND rel_path=?",
                        [(fid, volume_id, rp) for rp, fid in counts["media"].items()])

        con.execute(
            "UPDATE volumes SET file_count=?, dir_count=?, total_size=?, root_id=?, scanned_at=? "
            "WHERE id=?",
            (counts["files"], counts["dirs"], counts["size"], next_id, db.now(), volume_id),
        )
        con.commit()
        return volume_id
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def _walk(con, volume_id, root, next_id, progress, cancelled, media_paths=frozenset()) -> dict:
    root_dev = os.stat(root).st_dev
    media_names = {p.rsplit("/", 1)[-1] for p in media_paths}
    media_found: dict[str, int] = {}
    file_rows: list[tuple] = []
    fts_rows: list[tuple] = []

    def flush():
        if file_rows:
            con.executemany(
                "INSERT INTO files(id, volume_id, parent_id, name, kind, size, mtime, ext) "
                "VALUES(?,?,?,?,?,?,?,?)",
                file_rows,
            )
            con.executemany("INSERT INTO files_fts(rowid, name) VALUES(?,?)", fts_rows)
            file_rows.clear()
            fts_rows.clear()

    root_id = next_id
    next_id += 1
    st = os.stat(root)
    file_rows.append((root_id, volume_id, None, os.path.basename(root) or root,
                      db.KIND_DIR, 0, st.st_mtime, None))

    dir_parent: dict[int, int | None] = {root_id: None}
    dir_size: dict[int, int] = {root_id: 0}
    n_files = n_dirs = 0
    last_report = 0.0
    stack = [(root, root_id)]

    while stack:
        path, dir_id = stack.pop()
        if cancelled and cancelled():
            raise ScanCancelled()
        try:
            it = os.scandir(path)
        except OSError:
            continue  # permission denied, vanished, I/O error: keep going
        with it:
            for entry in it:
                try:
                    is_link = entry.is_symlink()
                    is_dir = not is_link and entry.is_dir(follow_symlinks=False)
                    est = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                name = _clean(entry.name)
                eid = next_id
                next_id += 1
                if is_dir:
                    kind, size, ext = db.KIND_DIR, 0, None
                    n_dirs += 1
                    dir_parent[eid] = dir_id
                    dir_size[eid] = 0
                    if est.st_dev == root_dev:  # don't wander into other mounts
                        stack.append((entry.path, eid))
                else:
                    kind = db.KIND_LINK if is_link else db.KIND_FILE
                    size = 0 if is_link else est.st_size
                    e = os.path.splitext(name)[1]
                    ext = e[1:].lower() if len(e) > 1 else None
                    n_files += 1
                    dir_size[dir_id] += size
                if name in media_names:
                    rel = _clean(os.path.relpath(entry.path, root))
                    if rel in media_paths:
                        media_found[rel] = eid
                file_rows.append((eid, volume_id, dir_id, name, kind, size, est.st_mtime, ext))
                fts_rows.append((eid, name))
                if len(file_rows) >= BATCH:
                    flush()
        if progress:
            t = time.monotonic()
            if t - last_report > 0.1:
                last_report = t
                progress(n_files + n_dirs, path)
    flush()

    # Folder sizes: children always have larger ids than their parent,
    # so walking ids in descending order rolls sizes up to the root.
    for did in sorted(dir_parent, reverse=True):
        p = dir_parent[did]
        if p is not None:
            dir_size[p] += dir_size[did]
    con.executemany("UPDATE files SET size=? WHERE id=?",
                    [(s, i) for i, s in dir_size.items()])
    if progress:
        progress(n_files + n_dirs, root)
    return {"files": n_files, "dirs": n_dirs, "size": dir_size[root_id], "media": media_found}
