"""Task panel entry points shared by the desktop and test harness."""

from .graph_controls import _graph_link, _open_sample, _series
from .graph_data import graph_data
from .panel_state import (
    CORES,
    CPU,
    GRAPH,
    INSPECT,
    LIST,
    MEMORY,
    WINDOWS,
    State,
    _amount,
    _count,
    _header,
    _state,
    host_label,
    inspect_link,
    size,
    when,
)
from .process_inspector import inspector_form
from .process_list import ProcessRows, process_form

__all__ = [
    "CORES",
    "CPU",
    "GRAPH",
    "INSPECT",
    "LIST",
    "MEMORY",
    "WINDOWS",
    "ProcessRows",
    "State",
    "_amount",
    "_count",
    "_graph_link",
    "_header",
    "_open_sample",
    "_series",
    "_state",
    "graph_data",
    "host_label",
    "inspect_link",
    "inspector_form",
    "process_form",
    "size",
    "when",
]
