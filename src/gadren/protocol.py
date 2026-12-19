"""TAUT StreamPush over a bounded binary pipe. Every launch needs a new Full."""

from __future__ import annotations

import time
from typing import IO, TYPE_CHECKING

import msgspec
from taut.ir.dsl import (
    BOOL,
    BYTES,
    FLOAT,
    INT,
    MISSING_OK,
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

from .model import FIELDS, Batch, Change, NamespaceTraffic, Row, SystemIO

if TYPE_CHECKING:
    from taut.ir.model import Schema

    from ._types import Fields

VERSION = 2
DEFAULT_BUFFER = 8
MAX_BUFFER = 256
MAX_FRAME = 1024 * 1024
MAX_BATCH = 32 * MAX_FRAME
CHUNK = MAX_FRAME - 4096
MAX_PARTS = 256
TYPES = (STR, FLOAT, INT, INT, INT, STR, BYTES)


EXTRA_TYPES = (STR, INT, STR, INT, FLOAT, INT, INT, INT, INT, INT, INT, INT, STR)
RELATION_TYPES = (INT, INT)
assert len(FIELDS) == len(TYPES) + len(EXTRA_TYPES) + len(RELATION_TYPES)


def _schema(
    cores: bool,
    extended: bool = False,
    relations: bool = False,
    system_io: bool = False,
) -> Schema:
    types = TYPES + EXTRA_TYPES if extended else TYPES
    if relations:
        types += RELATION_TYPES
    return schema(
        service("Gadren", method("tasks", role="out", shape="stream", out=Ref.Part)),
        Start=Msg(
            version=F(1, INT),
            key=F(2, BYTES),
            interval_ms=F(3, INT),
            cpu_per_core=F(4, BOOL, optional=MISSING_OK),
            process_counters=F(5, BOOL, optional=MISSING_OK),
            process_relations=F(6, BOOL, optional=MISSING_OK),
            system_io=F(7, BOOL, optional=MISSING_OK),
            buffer_samples=F(8, INT, optional=MISSING_OK),
        ),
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
                key: F(
                    i,
                    t,
                    optional=MISSING_OK
                    if i >= 3 + len(TYPES)
                    else key in {"cpu", "rss", "shared", "threads"},
                )
                for i, (key, t) in enumerate(zip(FIELDS, types), 3)
            },
        ),
        Patch=Msg(
            pid=F(1, INT),
            birth=F(2, INT),
            mask=F(3, INT),
            **{
                key: F(i, t, optional=MISSING_OK if i >= 4 + len(TYPES) else True)
                for i, (key, t) in enumerate(zip(FIELDS, types), 4)
            },
        ),
        Exit=Msg(pid=F(1, INT), birth=F(2, INT)),
        Network=Msg(
            netns=F(1, STR),
            received_bytes=F(2, INT),
            received_packets=F(3, INT),
            sent_bytes=F(4, INT),
            sent_packets=F(5, INT),
        ),
        SystemIO=Msg(
            **{
                key: F(i, INT, optional=MISSING_OK)
                for i, key in enumerate(SystemIO.__struct_fields__, 1)
            }
        ),
        Batch=Msg(
            **(
                {"system_io": F(14, Ref.SystemIO, optional=MISSING_OK)}
                if system_io
                else {}
            ),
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
            **(
                {"namespaces": F(13, List(Ref.Network), optional=MISSING_OK)}
                if extended
                else {}
            ),
            **(
                {"cpu_per_core": F(12, List(FLOAT), optional=MISSING_OK)}
                if cores
                else {}
            ),
        ),
    )


# Older monitors build a Batch directly from the decoded fields. Only
# send the new tag when the monitor advertised it in Start.
SCHEMAS = {
    (cores, extended, relations, io): _schema(cores, extended, relations, io)
    for io in (False, True)
    for cores in (False, True)
    for extended, relations in ((False, False), (True, False), (True, True))
}
SCHEMA = SCHEMAS[True, True, True, True]


def _push(out: IO[bytes], name: str, values: Fields) -> None:
    payload = codec.encode(SCHEMA, name, values)
    body = codec.encode(stream.SCHEMA, "StreamPush", {"payload": payload})
    if len(body) + 1 > MAX_FRAME:
        raise ValueError("frame exceeds limit")
    framing.write_frame(out, stream.StreamMsgType.push.value, body)
    out.flush()


def _read(source: IO[bytes], name: str) -> Fields:
    def exact(n: int) -> bytearray:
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


def start(
    out: IO[bytes], key: bytes, interval_ms: int, buffer_samples: int = DEFAULT_BUFFER
) -> None:
    _push(
        out,
        "Start",
        {
            "version": VERSION,
            "key": key,
            "interval_ms": interval_ms,
            "cpu_per_core": True,
            "process_counters": True,
            "process_relations": True,
            "system_io": True,
            "buffer_samples": buffer_samples,
        },
    )


def read_start(source: IO[bytes]) -> Fields:
    cfg = _read(source, "Start")
    if (
        cfg["version"] != VERSION
        or len(cfg["key"]) not in (0, 32)
        or not 250 <= cfg["interval_ms"] <= 60000
    ):
        raise ValueError("incompatible startup")
    if cfg["buffer_samples"] is None:
        cfg["buffer_samples"] = DEFAULT_BUFFER
    if not 1 <= cfg["buffer_samples"] <= MAX_BUFFER:
        raise ValueError("invalid sample buffer")
    return cfg


def hello(
    out: IO[bytes], epoch: str, boot: str, build: str, interval_ms: int, platform: str
) -> None:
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


def read_hello(source: IO[bytes], interval_ms: int) -> Fields:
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


def send(
    out: IO[bytes],
    batch: Batch,
    chunk: int = CHUNK,
    *,
    cores: bool = True,
    extended: bool = True,
    relations: bool = True,
    system_io: bool = True,
) -> None:
    relations = extended and relations
    keys = (
        FIELDS
        if relations
        else FIELDS[: len(TYPES) + (len(EXTRA_TYPES) if extended else 0)]
    )
    fields = msgspec.structs.asdict(batch)
    fields["system_io"] = msgspec.structs.asdict(batch.system_io)
    fields["namespaces"] = [
        dict(netns=key, **msgspec.structs.asdict(stats))
        for key, stats in batch.namespaces.items()
    ]
    fields["adds"] = [msgspec.structs.asdict(r) for r in batch.adds]
    fields["exits"] = [{"pid": p, "birth": b} for p, b in batch.exits]
    fields["changes"] = [
        dict(
            pid=c.pid,
            birth=c.birth,
            mask=sum(1 << i for i, k in enumerate(keys) if k in c.values),
            **{k: c.values.get(k) for k in keys},
        )
        for c in batch.changes
        if not c.values.keys().isdisjoint(keys)
    ]
    raw = codec.encode(SCHEMAS[cores, extended, relations, system_io], "Batch", fields)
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


def receive(source: IO[bytes], *, assembly_timeout: float = 10) -> Batch:
    data = bytearray()
    deadline = 0.0
    for i in range(MAX_PARTS):
        part = _read(source, "Part")
        header = (part["epoch"], part["seq"], part["parts"])
        if not i:
            expected = header
            deadline = time.monotonic() + assembly_timeout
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
    return decode_batch(bytes(data), expected[:2])


def decode_batch(data: bytes, expected: tuple[str, int] | None = None) -> Batch:
    try:
        fields = codec.decode(SCHEMA, "Batch", data)
        if expected is not None and (fields["epoch"], fields["seq"]) != expected:
            raise ValueError
        fields["system_io"] = SystemIO(**(fields["system_io"] or {}))
        fields["cpu_per_core"] = tuple(fields["cpu_per_core"] or ())
        namespaces = {}
        for entry in fields["namespaces"] or ():
            key = entry.pop("netns")
            if key in namespaces:
                raise ValueError
            namespaces[key] = NamespaceTraffic(**entry)
        fields["namespaces"] = namespaces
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
