"""Identify disks and mounted filesystems using util-linux (findmnt, lsblk).

Works the same on every desktop environment: it only needs util-linux, which
every mainstream Linux distribution ships.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass

# Filesystems that are never worth cataloguing.
_PSEUDO_FS = {
    "proc", "sysfs", "devtmpfs", "devpts", "tmpfs", "cgroup", "cgroup2", "pstore",
    "bpf", "securityfs", "debugfs", "tracefs", "configfs", "fusectl", "mqueue",
    "hugetlbfs", "autofs", "efivarfs", "binfmt_misc", "ramfs", "rpc_pipefs",
    "nsfs", "squashfs", "overlay", "fuse.portal", "fuse.gvfsd-fuse", "zram",
}


@dataclass
class MountInfo:
    target: str           # mount point
    source: str           # /dev/sdb1 etc.
    fstype: str
    uuid: str | None
    label: str | None
    size: int | None
    avail: int | None
    model: str | None = None
    serial: str | None = None
    removable: bool = False

    @property
    def display(self) -> str:
        name = self.label or os.path.basename(self.target.rstrip("/")) or self.target
        return name


def _run_json(cmd: list[str]) -> dict:
    if not shutil.which(cmd[0]):
        return {}
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=10, check=True).stdout
        return json.loads(out) if out.strip() else {}
    except (subprocess.SubprocessError, json.JSONDecodeError):
        return {}


def _to_int(v) -> int | None:
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _device_details() -> dict[str, dict]:
    """Map partition path -> {model, serial, removable}, inheriting from parent disk."""
    data = _run_json(["lsblk", "-J", "-b", "-o", "PATH,PKNAME,MODEL,SERIAL,RM,HOTPLUG"])
    nodes: list[dict] = []

    def flatten(ns):  # lsblk may return a tree or a flat list depending on version
        for n in ns or []:
            nodes.append(n)
            flatten(n.get("children"))

    flatten(data.get("blockdevices"))
    by_path = {n.get("path"): n for n in nodes if n.get("path")}

    def lookup(n, key, depth=0):
        v = n.get(key)
        if v or depth > 4 or not n.get("pkname"):
            return v
        parent = by_path.get("/dev/" + n["pkname"])
        return lookup(parent, key, depth + 1) if parent else v

    result: dict[str, dict] = {}
    for path, n in by_path.items():
        model = lookup(n, "model")
        result[path] = {
            "model": model.strip() if model else None,
            "serial": lookup(n, "serial") or None,
            "removable": bool(lookup(n, "rm") or lookup(n, "hotplug")),
        }
    return result


def _source_device(source: str) -> str:
    # btrfs sources look like /dev/nvme0n1p2[/@home]
    return source.split("[", 1)[0]


def _from_findmnt(fs: dict, details: dict[str, dict]) -> MountInfo:
    src = fs.get("source") or ""
    d = details.get(_source_device(src), {})
    return MountInfo(
        target=fs.get("target") or "",
        source=src,
        fstype=fs.get("fstype") or "",
        uuid=fs.get("uuid") or None,
        label=fs.get("label") or None,
        size=_to_int(fs.get("size")),
        avail=_to_int(fs.get("avail")),
        model=d.get("model"),
        serial=d.get("serial"),
        removable=d.get("removable", False),
    )


_FINDMNT_COLS = "TARGET,SOURCE,FSTYPE,UUID,LABEL,SIZE,AVAIL"


def mount_for_path(path: str) -> MountInfo | None:
    """Find the filesystem that contains `path`."""
    data = _run_json(["findmnt", "-J", "-b", "-T", path, "-o", _FINDMNT_COLS])
    fss = data.get("filesystems") or []
    if not fss:
        return None
    return _from_findmnt(fss[0], _device_details())


def list_mounts() -> list[MountInfo]:
    """Real (non-pseudo) mounted filesystems, removable media first."""
    data = _run_json(["findmnt", "-J", "-b", "-l", "-o", _FINDMNT_COLS])
    details = _device_details()
    seen_targets = set()
    mounts = []
    for fs in data.get("filesystems") or []:
        fstype = fs.get("fstype") or ""
        target = fs.get("target") or ""
        if fstype in _PSEUDO_FS or target in seen_targets:
            continue
        if target.startswith(("/proc", "/sys", "/dev", "/run/user", "/var/lib/docker", "/snap")):
            continue
        if target in ("/boot", "/boot/efi", "/efi"):
            continue
        seen_targets.add(target)
        mounts.append(_from_findmnt(fs, details))
    mounts.sort(key=lambda m: (not m.removable, m.target))
    return mounts


def mounted_uuids() -> dict[str, str]:
    """UUID -> current mount point, for showing which catalogued disks are online."""
    data = _run_json(["findmnt", "-J", "-l", "-o", "TARGET,UUID"])
    out: dict[str, str] = {}
    for fs in data.get("filesystems") or []:
        u = fs.get("uuid")
        if u and u not in out:
            out[u] = fs.get("target")
    return out


def current_location(volume_row, uuids: dict[str, str] | None = None) -> str | None:
    """Where a catalogued volume can be found right now, or None if offline."""
    uuids = mounted_uuids() if uuids is None else uuids
    uuid = volume_row["uuid"]
    if uuid and uuid in uuids:
        base = os.path.join(uuids[uuid], volume_row["rel_root"] or "")
        return base if os.path.isdir(base) else None
    # No UUID (e.g. network share): trust the last mount path if it exists.
    if not uuid and volume_row["last_mount"]:
        base = os.path.join(volume_row["last_mount"], volume_row["rel_root"] or "")
        return base if os.path.isdir(base) else None
    return None
