"""Gadren v1 snapshots carried in TAUT's one-way stream producer frames."""

from dataclasses import asdict
from typing import BinaryIO

from taut.ir.dsl import FLOAT, INT, STR, F, List, Msg, Ref, method, schema, service
from taut.wire import codec
from taut_shape.stream import _generated as stream
from taut_shape.stream import wire
from taut_shape.tool import framing

from .collector import Process, Snapshot

SCHEMA = schema(
    service("Gadren", method("tasks", role="out", shape="stream", out=Ref.Snapshot)),
    Process=Msg(
        pid=F(1, INT), name=F(2, STR), cpu=F(3, FLOAT, optional=True),
        rss=F(4, INT, optional=True), next_id=5,
    ),
    Snapshot=Msg(
        host=F(1, STR), timestamp=F(2, INT), cpu=F(3, FLOAT),
        total=F(4, INT), available=F(5, INT),
        processes=F(6, List(Ref.Process)), next_id=7,
    ),
)
MAX_FRAME = 16 * 1024 * 1024


def write_snapshot(output: BinaryIO, snapshot: Snapshot) -> None:
    payload = codec.encode(SCHEMA, "Snapshot", asdict(snapshot))
    body = codec.encode(stream.SCHEMA, "StreamPush", {"payload": payload})
    if len(body) + 1 > MAX_FRAME:
        raise ValueError("Snapshot exceeds the frame limit")
    framing.write_frame(output, stream.StreamMsgType.push.value, body)
    output.flush()


def _exact(source: BinaryIO, size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        chunk = source.read(size - len(data))
        if not chunk:
            raise EOFError("Truncated TAUT frame")
        data.extend(chunk)
    return bytes(data)


def read_snapshot(source: BinaryIO) -> Snapshot | None:
    # TAUT's CLI reader tolerates truncated tails and accepts any u32 size.
    # Bound the frame before reading from SSH and report mid-frame disconnects.
    first = source.read(1)
    if not first:
        return None
    size = int.from_bytes(first + _exact(source, 3), "little")
    if not 1 <= size <= MAX_FRAME:
        raise ValueError("Invalid TAUT frame size. Check remote shell output.")
    frame = _exact(source, size)
    message = wire.decode_input(framing.Frame(frame[0], frame[1:]))
    if not isinstance(message, stream.StreamPush):
        raise ValueError("Expected a TAUT StreamPush")
    fields = codec.decode(SCHEMA, "Snapshot", message.payload)
    processes = tuple(Process(**row) for row in fields.pop("processes"))
    return Snapshot(**fields, processes=processes)
