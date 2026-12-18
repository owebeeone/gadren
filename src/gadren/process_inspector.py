"""Process inspector and process-specific graph controls."""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING

from gryth import ToolLink
from pyrolyze.desktop import PanelItem as Item

from .graph_controls import _open_sample
from .panel_state import GRAPH, LIST, _amount, _count, _header, _state, inspect_link

if TYPE_CHECKING:
    from gryth_pyrolyze.binding import Binding

    from .model import Row
    from .panel_state import State
    from .store import View


def inspector_form(tab: Binding) -> list[Item]:
    s = _state(tab)
    identity = (
        (tab.params.get("boot", ""), tab.params["pid"], tab.params["birth"])
        if "pid" in tab.params
        else None
    )
    v, items = _header(s, identity)
    if not v or v.sample is None:
        return items
    pid = tab.params.get("pid")
    if pid is None:
        return items + [
            Item(
                "pick",
                "hint",
                "Select a name in Process List to open a separate inspector.",
            ),
            Item(
                "list",
                "button",
                "Open Process List",
                lambda: tab.desk.open(ToolLink(LIST)),
            ),
        ]
    r = selected_process(tab, s, v, items)
    if r is None:
        return items
    ended = r is v.exits.get(pid)
    assert s.trend is not None

    def open_metrics() -> None:
        params = dict(
            inspect_link(r, v, s.source.name, tab.params.get("origin")).params
        )
        if s.history:
            params.update(version=v.version, history_recording=v.recording)
        params["seconds"] = s.window
        tab.desk.open(ToolLink(GRAPH, params))

    cpu, memory = s.trend.series(v, r, ended, seconds=s.window)
    items.extend(
        [
            Item(
                "process",
                "heading",
                f"{r.name}   ·   PID {pid}" + ("   ·   Exited" if ended else ""),
                row="process-heading",
            ),
            Item(
                "menu",
                "time-range",
                "Graph time window",
                value=s.window,
                row="process-heading",
            ),
            Item("cpu-key", "label", f"CPU  ·  0–{cpu.maximum}%", row="keys"),
            Item("mem-key", "label", "RESIDENT MEMORY", row="keys"),
            Item(
                "cpu",
                "label",
                cpu.label(r.cpu) if r.cpu is not None else "—",
                row="stats",
            ),
            Item(
                "mem",
                "label",
                memory.label(r.rss) if r.rss is not None else "—",
                row="stats",
            ),
            Item(
                "process-cpu",
                "chart",
                "Process CPU · " + cpu.period,
                lambda point: _open_sample(tab, s.source, point),
                value=cpu,
                row="process-charts",
            ),
            Item(
                "process-rss",
                "chart",
                "Resident memory · " + memory.period,
                lambda point: _open_sample(tab, s.source, point),
                value=memory,
                row="process-charts",
            ),
        ]
    )
    items.append(Item("open-metrics", "button", "Graph process metrics", open_metrics))
    if s.trend.status:
        items.append(Item("partial", "hint", s.trend.status))
    items.extend(
        [
            Item(
                "owner",
                "label",
                f"User   {r.username or '—'}     •     UID   {r.uid if r.uid is not None else '—'}",
            ),
            Item(
                "parentage",
                "label",
                f"Parent PID   {r.ppid if r.ppid is not None else '—'}     •     Process group   {r.pgid if r.pgid is not None else '—'}",
            ),
            Item(
                "kind",
                "label",
                f"Kind   {r.kind or '—'}     •     Idle wake-ups   {_count(r.idle_wakeups)}",
            ),
            Item(
                "usage",
                "label",
                f"Threads   {_count(r.threads)}     •     Shared memory   {_amount(r.shared)}",
            ),
            Item(
                "gpu",
                "label",
                f"GPU   {f'{r.gpu_percent:g}%' if r.gpu_percent is not None else '—'}     •     GPU time   {f'{r.gpu_time_ns / 1e9:.3f} s' if r.gpu_time_ns is not None else '—'}",
            ),
            Item(
                "disk",
                "label",
                f"Disk read   {_amount(r.disk_read_bytes)}     •     Written   {_amount(r.disk_written_bytes)}",
            ),
            Item(
                "traffic",
                "label",
                f"Sent   {_amount(r.network_bytes_sent)}     •     Received   {_amount(r.network_bytes_received)}",
            ),
            Item(
                "packets",
                "label",
                f"Packets sent   {_count(r.network_packets_sent)}     •     Received   {_count(r.network_packets_received)}",
            ),
        ]
    )
    if r.netns:
        traffic = v.sample.namespaces.get(r.netns)
        members = sum(p.netns == r.netns for p in v.sample.rows.values())
        items.extend(
            [
                Item(
                    "ns-title",
                    "heading",
                    f"Shared network traffic  ·  Namespace {r.netns}",
                ),
                Item(
                    "ns-count",
                    "hint",
                    f"{members} monitored processes  ·  All interfaces including loopback",
                ),
            ]
        )
        if traffic:
            items.extend(
                [
                    Item(
                        "ns-bytes",
                        "label",
                        f"Sent   {_amount(traffic.sent_bytes)}     •     Received   {_amount(traffic.received_bytes)}",
                    ),
                    Item(
                        "ns-packets",
                        "label",
                        f"Packets sent   {_count(traffic.sent_packets)}     •     Received   {_count(traffic.received_packets)}",
                    ),
                ]
            )
        else:
            items.append(
                Item(
                    "ns-missing", "hint", "Shared counters unavailable for this sample"
                )
            )
    can_act = (
        not s.loading
        and not s.history
        and v.live()
        and v.sample.epoch == tab.params["epoch"]
        and not ended
        and bool(r.birth)
        and not v.machine.host
        and pid > 1
        and pid != os.getpid()
    )
    if not can_act:
        items.append(
            Item("inactive", "hint", "Actions require a verified live local process.")
        )
    else:
        items.extend(
            [
                Item(
                    "grace",
                    "button",
                    "Request exit…",
                    lambda confirm: s.action(v, r, False, confirm),
                    enabled=sys.platform != "win32",
                    row="action",
                ),
                Item(
                    "force",
                    "button",
                    "Force terminate…",
                    lambda confirm: s.action(v, r, True, confirm),
                    row="action",
                ),
            ]
        )
    if not r.sealed:
        s.revealed = None
        items.append(
            Item(
                "unavailable",
                "hint",
                "Details unavailable · "
                + ("metrics only" if v.machine.metrics_only else r.detail),
            )
        )
    elif s.revealed and s.revealed[0] == r.sealed:
        items.append(
            Item(
                "hide",
                "button",
                "Hide protected details",
                lambda: setattr(s, "revealed", None),
            )
        )
        lines = []
        for field_name, content in s.revealed[1].items():
            values = (
                [f"{k}={v}" for k, v in content.items()]
                if isinstance(content, dict)
                else content
                if isinstance(content, list)
                else [content]
            )
            for index, value in enumerate(values or ["(empty)"]):
                text = str(value) if value is not None else "Unavailable"
                for start in range(0, max(1, len(text)), 94):
                    lines.append(
                        f"{field_name.title()} {index + 1}   {text[start : start + 94]}"
                    )
        i = s.detail_page
        items.extend(
            [
                Item(
                    "detail-prev",
                    "button",
                    "Previous",
                    lambda: setattr(s, "detail_page", i - 10),
                    enabled=i > 0,
                    row="details",
                ),
                Item(
                    "detail-pos",
                    "label",
                    f"{i + 1}–{min(i + 10, len(lines))} of {len(lines)}",
                    row="details",
                ),
                Item(
                    "detail-next",
                    "button",
                    "Next",
                    lambda: setattr(s, "detail_page", i + 10),
                    enabled=i + 10 < len(lines),
                    row="details",
                ),
            ]
        )
        for n, line in enumerate(lines[i : i + 10]):
            items.append(Item("detail-" + str(n), "hint", line))
    else:
        s.revealed = None
        items.append(
            Item("show", "button", "Reveal protected details", lambda: s.reveal(v, r))
        )
    return items


def selected_process(tab: Binding, s: State, v: View, items: list[Item]) -> Row | None:
    """Use the same lifetime and boot checks for inspectors and graphs."""
    assert v.sample is not None
    pid = tab.params["pid"]
    birth = tab.params["birth"]
    r = v.sample.rows.get(pid)
    if r is None or r.birth != birth:
        r = v.exits.get(pid)
    boot = tab.params.get("boot")
    same_identity = v.sample.epoch == tab.params["epoch"]
    if birth and boot:
        # A process can survive a monitor restart. Never cross a machine reboot.
        same_identity = v.boot == boot
    if not birth:
        same_identity = (
            same_identity
            and s.history is not None
            and v.recording == tab.params.get("history_recording", s.source.name)
            and v.version == tab.params["version"]
        )
    if not r or not same_identity or r.birth != birth:
        s.revealed = None
        items.extend(
            [
                Item(
                    "absent",
                    "hint",
                    "Process no longer observed in this sample. Move the slider back to inspect its history.",
                )
            ]
        )
        return None
    title = r.name or f"PID {pid}"
    assert s.trend is not None
    if tab.tool_id == GRAPH:
        title += " · Graph"
    if title != tab.title:
        tab.atoms[tab.keys.TITLE].set(title)
    if not r.birth:
        items.append(
            Item(
                "uncertain",
                "hint",
                "Identity unavailable. This observation belongs only to this sample.",
            )
        )
    return r
