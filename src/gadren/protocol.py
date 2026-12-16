"""TAUT StreamPush over a bounded binary pipe. Every launch needs a new Full."""

import time
from typing import BinaryIO

import msgspec
from taut.ir.dsl import (
    BYTES,
    FLOAT,
    INT,
    STR,
    F,
    List,
    Msg,
    Ref,
    method,
    schema,
    service,
)
from taut.wire import codec
from taut_shape.stream import _generated as stream
from taut_shape.stream import wire
from taut_shape.tool import framing

from .model import FIELDS, Batch, Change, Row

VERSION = 2
MAX_FRAME = 1024 * 1024
MAX_BATCH = 32 * MAX_FRAME
CHUNK = MAX_FRAME - 4096
MAX_PARTS = 256
TYPES = (STR, FLOAT, INT, INT, INT, STR, BYTES)

SCHEMA = schema(
    service("Gadren", method("tasks", role="out", shape="stream", out=Ref.Part)),
    Start=Msg(version=F(1, INT), key=F(2, BYTES), interval_ms=F(3, INT)),
    Hello=Msg(
        version=F(1, INT),
        epoch=F(2, STR),
        boot=F(3, STR),
        build=F(4, STR),
        interval_ms=F(5, INT),
        platform=F(6, STR),
    ),
    Part=Msg(
        epoch=F(1, STR),
        seq=F(2, INT),
        index=F(3, INT),
        parts=F(4, INT),
        data=F(5, BYTES),
    ),
    Row=Msg(
        pid=F(1, INT),
        birth=F(2, INT),
        **{
            key: F(i, t, optional=key in {"cpu", "rss", "shared", "threads"})
            for i, (key, t) in enumerate(zip(FIELDS, TYPES), 3)
        },
    ),
    Patch=Msg(
        pid=F(1, INT),
        birth=F(2, INT),
        mask=F(3, INT),
        **{
            key: F(i, t, optional=True)
            for i, (key, t) in enumerate(zip(FIELDS, TYPES), 4)
        },
    ),
    Exit=Msg(pid=F(1, INT), birth=F(2, INT)),
    Batch=Msg(
        epoch=F(1, STR),
        seq=F(2, INT),
        base=F(3, INT),
        clock=F(4, INT),
        cpu=F(5, FLOAT),
        total=F(6, INT),
        available=F(7, INT),
        wall=F(8, INT),
        adds=F(9, List(Ref.Row)),
        changes=F(10, List(Ref.Patch)),
        exits=F(11, List(Ref.Exit)),
    ),
)


def _push(out: BinaryIO, name: str, values: dict):
    payload = codec.encode(SCHEMA, name, values)
    body = codec.encode(stream.SCHEMA, "StreamPush", {"payload": payload})
    if len(body) + 1 > MAX_FRAME:
        raise ValueError("frame exceeds limit")
    framing.write_frame(out, stream.StreamMsgType.push.value, body)
    out.flush()


def _read(source: BinaryIO, name: str):
    def exact(n):
        buf = bytearray()
        while len(buf) < n:
            part = source.read(n - len(buf))
            if not part:
                raise EOFError("stream ended")
            buf.extend(part)
        return buf

    size = int.from_bytes(exact(4), "little")
    if not 1 <= size <= MAX_FRAME:
        raise ValueError("invalid frame length")
    raw = exact(size)
    try:
        msg = wire.decode_input(framing.Frame(raw[0], bytes(raw[1:])))
        if not isinstance(msg, stream.StreamPush):
            raise TypeError
        return codec.decode(SCHEMA, name, msg.payload)
    except Exception:  # noqa: BLE001 - sanitize invalid remote input
        raise ValueError("invalid TAUT frame") from None


def start(out, key: bytes, interval_ms: int):
    _push(out, "Start", {"version": VERSION, "key": key, "interval_ms": interval_ms})


def read_start(source):
    cfg = _read(source, "Start")
    if (
        cfg["version"] != VERSION
        or len(cfg["key"]) not in (0, 32)
        or not 250 <= cfg["interval_ms"] <= 60000
    ):
        raise ValueError("incompatible startup")
    return cfg


def hello(out, epoch, boot, build, interval_ms, platform):
    _push(
        out,
        "Hello",
        {
            "version": VERSION,
            "epoch": epoch,
            "boot": boot,
            "build": build,
            "interval_ms": interval_ms,
            "platform": platform,
        },
    )


def read_hello(source, interval_ms):
    header = _read(source, "Hello")
    if (
        header["version"] != VERSION
        or header["interval_ms"] != interval_ms
        or not header["epoch"]
        or not header["boot"]
        or any(len(v) > 128 for v in header.values() if isinstance(v, str))
    ):
        raise ValueError("incompatible collector")
    return header


def send(out, batch, chunk=CHUNK):
    fields = msgspec.structs.asdict(batch)
    fields["adds"] = [msgspec.structs.asdict(r) for r in batch.adds]
    fields["exits"] = [{"pid": p, "birth": b} for p, b in batch.exits]
    fields["changes"] = [
        dict(
            pid=c.pid,
            birth=c.birth,
            mask=sum(1 << i for i, k in enumerate(FIELDS) if k in c.values),
            **{k: c.values.get(k) for k in FIELDS},
        )
        for c in batch.changes
    ]
    raw = codec.encode(SCHEMA, "Batch", fields)
    count = (len(raw) + chunk - 1) // chunk
    if len(raw) > MAX_BATCH or count > MAX_PARTS:
        raise ValueError("snapshot exceeds limit")
    for i in range(count):
        _push(
            out,
            "Part",
            {
                "epoch": batch.epoch,
                "seq": batch.seq,
                "index": i,
                "parts": count,
                "data": raw[i * chunk : (i + 1) * chunk],
            },
        )


def receive(source) -> Batch:
    data = bytearray()
    deadline = None
    for i in range(MAX_PARTS):
        part = _read(source, "Part")
        header = (part["epoch"], part["seq"], part["parts"])
        if not i:
            expected = header
            deadline = time.monotonic() + 10
        if (
            header != expected
            or part["index"] != i
            or not 1 <= part["parts"] <= MAX_PARTS
            or len(data) + len(part["data"]) > MAX_BATCH
            or time.monotonic() > deadline
        ):
            raise ValueError("incomplete batch")
        data.extend(part["data"])
        if i + 1 == part["parts"]:
            break
    try:
        fields = codec.decode(SCHEMA, "Batch", bytes(data))
        if (fields["epoch"], fields["seq"]) != expected[:2]:
            raise ValueError
        fields["adds"] = [Row(**r) for r in fields["adds"]]
        fields["exits"] = [(r["pid"], r["birth"]) for r in fields["exits"]]
        changes = []
        for p in fields["changes"]:
            if not 0 < p["mask"] < 1 << len(FIELDS):
                raise ValueError
            values = {}
            for i, k in enumerate(FIELDS):
                if p["mask"] & (1 << i):
                    if p[k] is None and k in ("name", "detail", "sealed"):
                        raise ValueError
                    values[k] = p[k]
                elif p[k] is not None:
                    raise ValueError
            changes.append(Change(p["pid"], p["birth"], values))
        return Batch(**(fields | {"changes": changes}))
    except Exception:  # noqa: BLE001 - never include received payload in errors
        raise ValueError("invalid TAUT batch") from None
