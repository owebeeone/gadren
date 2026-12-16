"""End-to-end TAUT stream, including the design's worked example."""

import io

import pytest

from gadren.model import Row, Snapshot, difference, reduce_batch
from gadren.protocol import receive, send


def test_worked_stream():
    a = Row(42, 1, "A", rss=20)
    c = Row(51, 2, "C")
    d = Row(42, 3, "D")
    snapshots = [
        Snapshot("e", 0, 10, 30, 100, 40, {42: a}),
        Snapshot("e", 1, 11, 40, 100, 30, {42: Row(42, 1, "A", rss=24), 51: c}),
        Snapshot("e", 2, 12, 20, 100, 20, {51: c, 42: d}),
    ]
    buf = io.BytesIO()
    state = None
    for expected in snapshots:
        batch = difference(state, expected)
        send(buf, batch, chunk=31)
        state = expected
    buf.seek(0)
    state = None
    for expected in snapshots:
        batch = receive(buf)
        state = reduce_batch(state, batch)
        assert state == expected
    assert batch.exits == [(42, 1)]
    with pytest.raises(EOFError):
        receive(io.BytesIO(buf.getvalue()[:41]))
    with pytest.raises(ValueError):
        reduce_batch(snapshots[0], batch)
    with pytest.raises(ValueError):
        reduce_batch(snapshots[1], batch.copy(epoch="other"))


def test_unreadable_identity_never_sticks():
    old = None
    for seq, birth in enumerate((3, 0, 0, 5)):
        new = Snapshot("a", seq, seq + 1, 5, 10, 2, {5: Row(5, birth, "X")})
        batch = difference(old, new)
        assert not batch.exits
        old = reduce_batch(old, batch)
        assert old == new


@pytest.mark.parametrize("data", [b"\xff" * 4, b"\0" * 4, b"\x02\0\0\0\xff\0"])
def test_bad_wire(data):
    with pytest.raises(ValueError):
        receive(io.BytesIO(data))


def test_incompatible_start_and_missing_part():
    from gadren import protocol

    buf = io.BytesIO()
    protocol._push(buf, "Start", {"version": 1, "key": b"", "interval_ms": 1000})
    with pytest.raises(ValueError):
        protocol.read_start(io.BytesIO(buf.getvalue()))
    snap = Snapshot("a", 0, 1, 0, 100, 42, {5: Row(5, 9, "test")})
    raw = io.BytesIO()
    send(raw, difference(None, snap), chunk=5)
    data = raw.getvalue()
    end = 4 + int.from_bytes(data[:4], "little")
    for stream in [data[end:], data[:end] + data]:
        with pytest.raises(ValueError):
            receive(io.BytesIO(stream))
