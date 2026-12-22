"""Disposable per-user timeline prefixes. Gyldan owns visibility and identity."""

from __future__ import annotations

import hashlib
import math
import tempfile
from pathlib import Path

import msgspec


class Prefix(msgspec.Struct):
    token: str
    points: list[tuple[float, int]]


def location(session: str, child: str, sample: str) -> Path:
    key = hashlib.sha256(msgspec.msgpack.encode((session, child, sample))).hexdigest()
    return Path.home() / ".gadren" / "positions" / key


def load(path: Path, first: int, last: int) -> Prefix | None:
    try:
        raw = path.read_bytes()
        payload = raw[32:]
        if hashlib.sha256(payload).digest() != raw[:32]:
            return None
        prefix = msgspec.msgpack.decode(payload, type=Prefix)
    except (OSError, msgspec.DecodeError):
        return None
    if not prefix.points or prefix.points[0][1] != first or not prefix.token:
        return None
    previous = first - 1
    for stamp, version in prefix.points:
        if not math.isfinite(stamp) or not previous < version <= last:
            return None
        previous = version
    return prefix


def save(path: Path, prefix: Prefix) -> None:
    payload = msgspec.msgpack.encode(prefix)
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temp = None
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
                temp = Path(out.name)
                out.write(hashlib.sha256(payload).digest())
                out.write(payload)
            temp.replace(path)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
    except OSError:
        # Read-only viewers and concurrent indexers can always walk the links.
        pass
