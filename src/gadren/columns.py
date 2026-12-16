"""Process columns. The first two stay pinned as a pane scrolls by field."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence


COLUMNS = {
    "pid": "PID",
    "name": "Process",
    "cpu": "CPU %",
    "rss": "RSS MiB",
    "disk_read_bytes": "Read",
    "disk_written_bytes": "Written",
    "network_bytes_received": "Net in",
    "network_bytes_sent": "Net out",
    "threads": "Threads",
    "idle_wakeups": "Wake-ups",
    "network_packets_received": "Pkts in",
    "network_packets_sent": "Pkts out",
    "ppid": "Parent PID",
    "pgid": "Group ID",
    "username": "User",
    "uid": "UID",
    "kind": "Kind",
    "shared": "Shared MiB",
    "gpu_percent": "GPU %",
    "gpu_time_ns": "GPU s",
}
TEXT = {"name", "username", "kind"}
SCROLL = tuple(COLUMNS)[2:]


def window(
    width: int, zoom: float, scale: float, offset: int
) -> tuple[int, tuple[str, ...]]:
    font = max(9, round(13.2 * zoom * scale / 10))
    count = min(
        len(SCROLL), max(2, (width - round(40 * zoom) - 16 * font) // (9 * font + 20))
    )
    start = max(0, min(offset, len(SCROLL) - count))
    return start, ("pid", "name", *SCROLL[start : start + count])


def sizes(fields: Sequence[str], available: int, size: int, gap: int) -> list[int]:
    widths = [round(4.6 * size) + 12, 0]
    for key in fields[2:]:
        em = {"cpu": 5.1, "rss": 5.8}.get(key, 8.2)
        widths.append(round(em * size) + 16)
    widths[-1] += 16
    space = available - (len(fields) - 4) * gap
    widths[1] = space - sum(widths)
    if widths[1] < 5 * size:
        factor = max(0, space - 5 * size) / sum(widths[0:1] + widths[2:])
        widths = [max(1, int(w * factor)) for w in widths]
        widths[1] = max(1, space - sum(widths) + widths[1])
    return widths
