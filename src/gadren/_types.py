"""Contracts shared by capture, history and desktop code. Import for typing only."""

from collections.abc import Callable
from typing import Any, Protocol

from .model import Batch, Row
from .recording_schema import View

# Decoded Gyldan properties and TAUT messages are heterogeneous at the wire boundary.
type Fields = dict[str, Any]
type ProcessDetails = dict[str, str | list[str] | dict[str, str] | None]
type NetworkSample = tuple[float, dict[int, tuple[int, ...]]]
type Delivery = tuple[Batch, str, str, float]
type NamespaceMap = dict[str, tuple[str, Fields]]
type RecordChange = tuple[str, str, Fields]
type RowPair = tuple[dict[int, Row], dict[int, Row]]
type LiveUpdate = View | str
type Check = Callable[[], None]
type SearchResult = tuple[View | None, bool]

# Receipt time, recording name and committed version identify a chart selection.
type Point = tuple[float, str, int]
type SeekPoint = tuple[float | None, str, int]
type TrendPoint = tuple[int, float, float, int, int]
type SystemValues = tuple[
    float, int, int, bool, tuple[float, ...] | None, Fields | None
]
type Box = tuple[int, int, int, int]
type Pick = Callable[[Point | None], None]


class HoverArea(Protocol):
    def target(self, x: float, y: float) -> Point | None: ...
    def hover(self, x: float, y: float) -> str: ...
