"""Linux network counters belong to the interfaces of a network namespace."""

from pathlib import Path


def namespace(pid, root=Path("/proc")):
    try:
        link = str((root / str(pid) / "ns/net").readlink())
    except OSError:
        return None
    if link.startswith("net:[") and link.endswith("]") and link[5:-1].isdigit():
        return link[5:-1]
    return None


def read_totals(pid, expected, root=Path("/proc")):
    """Sum each interface once, including loopback. Never charge this to a PID."""
    if namespace(pid, root) != expected:
        return None
    try:
        lines = (root / str(pid) / "net/dev").read_bytes().splitlines()[2:]
        totals = [0, 0, 0, 0]
        if not lines:
            return None
        for line in lines:
            _, values = line.rsplit(b":", 1)
            fields = values.split()
            if len(fields) < 16:
                return None
            for out, index in enumerate((0, 1, 8, 9)):
                totals[out] += int(fields[index])
    except (OSError, ValueError):
        return None
    if namespace(pid, root) != expected:
        return None
    return tuple(totals)
