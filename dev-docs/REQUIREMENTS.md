# Gadren requirements

**Draft for review · 16 December 2026**

Gadren is an extensible desktop application for understanding what a machine
is doing. Its first tool is a read-only Task Manager. A user should be able
to investigate high CPU or memory use on the current machine, then use the
same view to inspect another machine over SSH.

## Product requirements

| ID | User requirement |
| --- | --- |
| G1 | Distribute Gadren as the Python package `gadren`, installable from PyPI on supported machines. A remote machine can run the collector without opening a desktop. |
| G2 | Host tools as Gryth plugins. Task Manager is the first plugin. Adding another tool should leave the existing tool's implementation intact. |
| G3 | Use GRIP to deliver changing data to a declarative PyRolyze view. Keep toolkit-specific APIs out of tool code so the same view can run with different desktop providers. |
| G4 | Show a live process list with process names, IDs, CPU usage and memory use, plus machine-wide CPU and memory. Refresh as processes appear and exit. |
| G5 | Use a performant, native-backed, cross-platform collector. Sampling and transport must allow the desktop to remain interactive. |
| G6 | Let the user select a local source or a remote machine with Gadren already installed. Launch the headless collector through SSH and stream snapshots using TAUT. Present both sources through the same Task Manager. |
| G7 | Use Gyldan as Gadren’s database backend. Stored application data, including any future recorded samples, belongs in Gyldan. |

**First slice.** Start with the live Task Manager. Gyldan is the selected
database. Recording, a shared timeline, process control, automatic remote
installation and additional tools are outside the first slice. This handoff
covers the local repository and requirements, with no publication or deployment.

## Proposed acceptance checks

These are candidate tests for the requirements above. They do not describe
completed functionality.

| Covers | What to try | What to observe |
| --- | --- | --- |
| G1 | Build a wheel and install it into separate clean desktop and headless environments. | The desktop opens Task Manager. The headless command emits data without importing a GUI. Check index installation separately when a release is authorized. |
| G2, G3 | Load the plugin through Gryth and drive the same view with known samples on two providers. | GRIP updates the displayed values on both providers. Closing the tab stops its worker and ignores late deliveries. |
| G4 | Start and exit a known workload. Compare several refreshes with OS tools. Include inaccessible processes and reused PIDs. | Rows appear and disappear. Unknown values are distinguishable from zero. A reused PID gets a fresh CPU baseline. |
| G5 | Measure sampling time, collector CPU, memory and UI response at representative process counts on each target OS. | The chosen refresh interval is sustainable. A slow viewer does not build an unbounded queue. Agree on budgets before judging performance. |
| G6 | Use a local SSH stand-in to launch the installed headless command and pass multiple real TAUT frames into the desktop. Then interrupt the stream or send a truncated frame. | The view identifies the source, updates repeatedly and marks failures. It never silently switches to local data. Verify real SSH separately on an authorized host. |
| G7 | When persistence is introduced, write a known record, close Gadren and reopen the same Gyldan store. | Gadren retrieves the record through its Gyldan backend. Test expiry and space recovery separately. |

## Implementation choices under review

- Use a native-backed library such as `psutil` for collection. Measure before
  considering a dedicated native extension.
- Offer a base headless install and optional desktop providers. Possible
  commands are `gadren` for local viewing, `gadren --ssh user@host` for remote
  viewing and `gadren collect` for binary output.
- Use the TAUT Python schema and codec from `taut-proto` and send each full
  snapshot as a `taut-shape` stream push. Keep diagnostics on stderr. A full
  snapshot lets a busy UI skip intermediate updates.
- Show process CPU as a percentage of one logical core and memory as resident
  bytes. Show machine CPU across all cores and memory using total and available
  bytes. Label units and make missing counters explicit.

### Open decisions for Task Manager

1. Which operating systems, Python versions and desktop providers should be
   qualified first? Which desktop install should be the default?
2. What process counts, refresh intervals and overhead are acceptable? Which
   filtering and sorting controls are essential?
3. How should users select SSH hosts and recover from disconnects? How should
   mismatched collector and viewer versions be reported?

## Recorded history and retention in Gyldan

A shared timeline could let a user select a time range once and compare
recorded CPU, memory, process and other tool data from the same machine.
This timeline is a future idea. The following proposal explores how Gyldan
could implement retention if recording is added.

**Retention goal.** Keep roughly a day of data and discard data that is two
days old. Explore dropping a copy-on-write handle for each expired time bucket
instead of deleting samples individually. The exact cutoff remains open.

**Proposed layout.** Create sibling buckets from a common parent containing just the schema. Each
bucket starts from the same baseline. Creating today from yesterday could
carry yesterday's samples into today's retained state.

```text
Schema parent
├── Day 1   expired
├── Day 2   retained
└── Day 3   collecting
```

In this example, removing Day 1 from the timeline is **logical expiry**.
**Storage reclamation** means the underlying space actually becomes reusable.
A successful query cutoff alone proves only expiry.

Gyldan Shared requirement SHR-72 in the `gyldan-shared` member's
`dev-docs/REQUIREMENTS.md` requires journal history to be retained. In
`gyldan-shared-py`, `src/gyldan_shared/core_provider.py` dispatches
`close_handle` and `native/core_provider.h` closes the handle. This does
not establish durable deletion of a bucket or reclamation of its journal.
The limitation matters for a disk budget and does not block live viewing.

### Open questions about retention

- Does a supported operation remove a child durably? What survives a restart,
  replay, a reader holding a snapshot or another reference to shared pages?
  Which bytes, if any, become reusable, and when?
- Should retention use calendar days or a rolling 24 hours? A daily bucket
  overlaps a rolling cutoff. Would hourly buckets give adequate precision?
- How should writers rotate buckets at the boundary, resume after a crash and
  route late samples? Which clock determines the bucket on a remote source?
- Can a small experiment rotate three sibling buckets, expire the oldest,
  reopen the store, verify the remaining timeline and measure journal and
  data storage separately?

## Other ideas

Future plugins might offer deeper process inspection, logs, services, network
activity, large-file and disk-usage analysis, a terminal or a code viewer.
Each needs its own scope and review. The timeline and these tools are ideas
only.
