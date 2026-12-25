from __future__ import annotations

import time


def human_size(n: int | None) -> str:
    if n is None:
        return ""
    f = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if f < 1024 or unit == "TB":
            return f"{int(f)} {unit}" if unit == "B" else f"{f:.1f} {unit}"
        f /= 1024
    return str(n)


def fmt_time(ts: float | None) -> str:
    if not ts:
        return ""
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


def parse_size(text: str) -> int | None:
    """'1.5G', '700M', '20k', '1234' -> bytes."""
    t = text.strip().upper().rstrip("B").strip()
    if not t:
        return None
    mult = 1
    for suf, m in (("K", 1024), ("M", 1024**2), ("G", 1024**3), ("T", 1024**4)):
        if t.endswith(suf):
            mult, t = m, t[:-1]
            break
    try:
        return int(float(t) * mult)
    except ValueError:
        return None
