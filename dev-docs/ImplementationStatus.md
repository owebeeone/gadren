# Gadren implementation and qualification

Local build 0.1.0, 16 December 2026. [Run instructions](../README.md),
[requirements](REQUIREMENTS.md) and [design](GadrenDesign.md).

The [process records probe](ProcessRecords.md) supersedes the packed storage
layout described below. The remainder of this document describes the earlier
build, including its historical measurements.

## Delivered behaviour and checks

The installed wheel on Apple silicon, macOS 26.6.2 and CPython 3.12.12
passed 31 tests in transactional mode, including the offline install test.
The wheel was built from the source distribution. Both plugin entry points
loaded. A separate headless CLI process committed four samples and an
independent reader observed sequence 3, stopped status and zero gaps.
A launch check ran the installed console script in a temporary home with Qt
offscreen. Combined `--metrics-only` opened a window, stopped at sequence 2
when closed, and `view` reopened the same recording without a new monitor.

| Phase | Implementation and evidence |
| --- | --- |
| 1 · Protocol | TAUT StreamPush frames carry a version 2 startup, hello and multipart batches. A fresh epoch starts with a full inventory. Deltas specify field masks, additions and exits. Tests cover corruption, missing parts, duplicate and lost sequences, access loss, changed identities and resync. |
| 2 · Capture | The macOS C++17 extension uses CPython's 3.12 stable ABI. It enumerates processes and checks task birth times with the GIL released. Its immutable previous inventory allows it to send only changed rows, new idle readings, detail refreshes and removals back to Python. A test reconstructs each snapshot from those deltas. Linux and Windows use the bundled Python adapter with psutil native counters. |
| 3 · Protection | The owner writes each sample and session cursor together. A simulated lost commit result is resolved by reopening and comparing the durable cursor and bytes. The collector uses a NaCl sealed box with a versioned key ID and protected boot, PID and birth context. A synthetic marker round-tripped through TAUT, exit history and authorised decryption. File scans included journals and indexes. Fake vault tests cover locked and missing keys. |
| 4 · History | Each recording owns a separate Gyldan Shared database. Machine, Session and Sample are versioned records. Logical buckets, gaps and details use encoded fields. Replay starts from a complete baseline at rotation, reconnect or every 60 samples. Tests cover concurrent readers, independent writers, expiry after stop, age and size separately and together, pinned reads and reopen. |
| 5 · Desktop | A Gyldan live selection wakes a shared reader. GRIP receives complete results through the Gryth UI guard. The same PyRolyze views ran with Qt 6 offscreen and Tk. Provider tests exercise two lists and two inspectors, filtering, sorting, docking and detaching. Lifecycle tests cover combined, headless and view-only ownership. |
| 6 · SSH | The local SSH substitute exercised preinstalled and managed collectors with real TAUT frames, local recording, a skipped batch and a new epoch. The managed test used a temporary home, supplied wheel and offline uv cache. Installer fixtures cover pip fallback, failed setup, changed directories and refusal to remove an active environment. |
| 7 · Controls | Local graceful exit and separately confirmed force were tested on disposable children. The controller rechecks a committed live target. Tests cover cancellation, historical refusal, denied permission and a changed birth token during confirmation. macOS uses an audit token. Linux requires pidfds and Windows force uses an opened handle checked against creation FILETIME. Remote actions are disabled pending policy. |
| 8 · Qualification | The installed Mac wheel, CLI, two UI providers, local IPC and isolated SSH substitute have been exercised. Remaining checks and limits follow. |

## Performance at one sample per second

Use [the probe](../tools/measure.py) in the installed environment. It measures
process CPU divided by elapsed wall time, with one busy core at 100%. Each
run uses live OS counters, synthetic process details, ephemeral public-key
encryption, a temporary Gyldan store and four seconds of warmup. Combined
mode includes the live query and one Qt Process List. The probe checks
sequence progress and gaps. No real process arguments, environment or
credential-store secrets are read. These are local measurements under
varying host load, without remote transport or a platform-wide workload
agreement.

```sh
python tools/measure.py --seconds 30
PYROLYZE_RUNTIME_MODE=transactional python tools/measure.py --backend qt6 --seconds 30
PYROLYZE_RUNTIME_MODE=direct python tools/measure.py --backend qt6 --seconds 30
```

The same local CPython 3.12 abi3 wheel was used for both runtime modes.
Its SHA-256 digest is
`f98135c6cd5244e34f8ae27b10d2b7919c3881698ab5c162298c8bec85bc5c29`.

The probe printed `TransactionalRuntimeMode(cache_tag='transactional')`
and `DirectRuntimeMode(cache_tag='direct')` in separate interpreters.
Direct mode stopped at tab creation. It has no valid CPU measurement.
The default remains transactional.

| Final 30-second workload | Result | Strict G5 limit |
| --- | --- | --- |
| Headless | 1.245% of one core with 896 processes | Below 1% · failed |
| Offscreen Qt 6, transactional | 5.129% of one core with 892 processes | Below 5% · failed |
| Offscreen Qt 6, direct | Failed to mount the first tab | No valid comparison |

The headless recorder reached sequence 34 with zero gaps. Its initial
4.06 seconds consumed 0.564 CPU seconds. The transactional live query advanced from sequence 4 to 34 during the
measurement. GRIP last showed 34 and the recorder reached 35 by shutdown,
with zero recorded gaps. The initial 4.42 seconds consumed 1.062 CPU seconds.

**Disposition.** The CPU gate remains open. The next useful experiments
are a verified lower-cost macOS bulk source that retains per-process birth
and counter accuracy, and a provider-supported update path for changing
cell text without reapplying full widget styles. These would need fresh
feasibility evidence or separately approved provider work. Reducing
sampling frequency, dropping protected details or suppressing updates
would change the workload.

### Where time went

Before optimisation the 30-second measurements were 1.483% headless and
6.277% combined with transactional Qt. A stopped recording with the
offscreen desktop open used about 1.95% over eight seconds. The installed
Qt host ticks every 32 ms. This baseline is included in combined results.

In shorter instrumented runs the process-list refresh path consumed about
411 ms of thread CPU across 438 calls. Retaining unchanged cells and layout
reduced that to about 172 ms across 437 calls. Invocation still resolves
the current row. Fresh reads now use the committed head and reuse the
already reduced baseline instead of reopening historical handles each tick.

A first optimised wheel used 5.175% in transactional Qt and 1.300%
headless over 30 seconds. The last layout change combines the name and PID
in one selectable cell, retaining both sort choices and all eleven visible
process rows.

The native boundary originally converted about 900 rows per tick. The
incremental run transferred roughly 160. A paced headless trace after that
change averaged 7.55 ms for native capture, 1.75 ms more for remaining
sampling including details, 0.21 ms for differencing and 3.06 ms for
recorder work including 2.27 ms publishing. A separate combined trace
measured about 2.24 ms per live selection advance. Durations are nested
where indicated. These traces are diagnostic and vary with load.

A standalone kernel probe of roughly 900 processes typically spent 6–8 ms
per sweep, including system enumeration, about 587 readable task records
and 309 access checks that returned no task counters. The faster PID-only
experiment lost the birth and name fallback for restricted rows. Gadren
keeps that fallback. The kernel sweep and durable publication alone can
consume most of the headless 10 ms allowance. A shorter 9-second development
run reached 0.911% headless and 3.319% combined. Those runs overlapped
other activity and cannot qualify sustained performance.

## Dependency findings and remaining work

**Qt direct mode.** With pyrolyze 0.1.5, pyrolyze-gryth 0.1.0 and
pyrolyze-qt6 0.1.4, the direct runtime rejects the first tab before the
timed interval. Both the Qt plugin test and a standalone Gryth Settings
tab with no Gadren imports reproduce `AuthoredMountError`. The error names
`magic-tabs.tab.1`, a `QWidget` and the `managed_window` content mount.
Opening the tab after mounting also failed. Tk direct mode fails similarly
with a Frame. This blocks a direct-mode
comparison on this stack. The default transactional route works. Investigate
Magic Tabs mount selection with the provider maintainers separately.
No runtime or provider has been patched. The following minimal case isolates
Qt from Gadren. Run it with direct mode and the Qt offscreen platform set
before launching Python.

```python
import asyncio
from gryth import ToolLink
from gryth_pyrolyze import Desktop, Navigation
from gryth_pyrolyze.components import settings_plugin
from pyrolyze import active_runtime_mode

print(active_runtime_mode())
desk = Desktop(backend="qt6", layout="main", navigation=Navigation("Check", menu_only=True))
desk.add(settings_plugin)
try:
    desk.open(ToolLink("gryth.settings"))
    native = desk.mount()
    try:
        desk.host.module.run(native, desk.host, 0.5)
    finally:
        desk.host.close()
        native.close()
finally:
    asyncio.run(desk.shutdown())
```

**Physical storage.** New queries enforce the age cutoff at local receipt
time and charge retained sample payloads by whole bucket. Current readers
can finish from their materialised snapshots. In a one-second-bucket fixture
with a 600-byte cap, retained payload fell within the cap at 430 bytes.
The data files remained 4,259,840 bytes. The journal grew from 12,856 to
20,536 bytes and stayed there after reader release. After stopping, no
sample remained visible at the simulated expiry time and the journal was
20,992 bytes. Gyldan Shared SHR-72 retains journal history. Physical deletion
and a hard disk quota remain unavailable through this route. Verify a
supported retirement mechanism before promising reclamation.

**Qualification and decisions.** No external publication, deployment or
remote host access occurred. Linux including Raspberry Pi ARM64, Windows,
Intel Mac, additional Python versions, AppKit and a real SSH host remain
unverified. Local cached wheel metadata for gyldan 0.0.0a15 lists Linux
x86-64 at manylinux 2.28, Linux ARM64 at 2.34, macOS 26 ARM64 and x86-64,
and Windows AMD64. Other targets' complete dependency sets were unavailable
offline. Verify the OS credential store, unlock prompts and real permission
boundaries separately. The remote bootstrap currently requires POSIX and
a trusted matching wheel. There is no generic Windows graceful exit.

The current policy creates independent writer sessions, refreshes protected
details on discovery, name change or a staggered 120-tick schedule and
requires a restart after failed key provisioning. The command line selects
the machine and environment. A monitor that cannot reconcile a write stops
safely. The next launch creates a new recording. There is no automatic
cross-session repair, duplicate-monitor suppression or remote control.
