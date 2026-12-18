# Gadren requirements

**Consolidated draft for review · 16 December 2026**

Gadren is an extensible systems application. Its first tool, Task Manager,
lets users see what a machine is doing, investigate a process after it exits
and act on a verified live process. The numbered requirements describe
intended behaviour. Proposals and open questions appear separately.

## Application and data flow

**G1 — Distribution and platforms.** Distribute one Python application,
`gadren`, installable from PyPI. Support every platform Gyldan supports,
including Linux, Raspberry Pi running Linux ARM64, Windows and macOS including
Apple silicon. Qualify Gadren itself on each target.

**G2 — Plugins.** Host tools as Gryth plugins on Qt 6. Keep
plugin logic, including actions and lifecycle handling, independent of the
GUI toolkit. Task Manager comprises two separate plugins, Process List and
Process Inspector. Each supports multiple instances in docked panels or
separate windows.

**G3 — Views.** Use the Qt 6 backend exclusively for the desktop. Express views
declaratively in PyRolyze. Keep native controls in the presentation layer. GRIP delivers reactive state from Gyldan live queries. The same
views work with local and remote data and can query stored history.

**G7 — Storage.** The monitor persists samples in Gyldan on the local
monitoring machine, even when the collector runs remotely. Viewers read
from Gyldan independently of collection. Support multiple readers and allow
independent writers to run concurrently where Gyldan's transaction and
handle model permits. Never assume concurrent writes to a single handle
are unrestricted.

**G8 — Operating modes.** Users start monitoring independently of opening
views. Opening or closing a panel does not start or stop a monitor.

| Mode | Behaviour |
| --- | --- |
| Combined (default) | Monitor and view in one program. Closing the application UI stops monitors it owns by default. |
| Monitor-only | Run headlessly and keep recording when a separate viewer exits. |
| View-only | Read live and historical data without starting collection. |

## Machines and collection

**G9 — Machine configuration.** Use one `Machine` concept in the existing
Gyldan data model for SSH connection settings, the installation environment,
collector version and monitoring parameters. SSH handles credentials.
Expose saved connections and their process lists through the Machines panel
in the Gadren menu. Keep monitor startup independent of opening a list.

**G6 — Collection sources.** Run a headless collector locally or launch it
remotely through SSH and stream samples using TAUT. Support a preinstalled
remote collector. Users may instead opt into automatic remote installation
in a dedicated virtual environment using `uv` with `pip` as the fallback.

**G10 — Interruptions.** Retry lost connections with increasing delays.
Identify the affected machine and show gaps in live and historical views.
Never fill missing intervals with zero usage or silently switch sources.

**G5 — Sampling and cost.** Use efficient native-backed OS collection and
keep the UI responsive. Sample once per second in routine operation. Measure
CPU as a percentage of **one core**. Include Gyldan writes and, when viewing,
live queries and rendering.

| Workload | Required CPU usage |
| --- | --- |
| Headless monitoring | Strictly below 1% of one core |
| Combined monitoring and UI, total | Strictly below 5% of one core |

A combined cost of 1% is a stretch target. Exceeding that target alone
does not fail the combined requirement.

## Task Manager

**G4 — Process List.** Show live process names, IDs, CPU and memory usage,
plus system CPU and memory totals. Reflect process starts and exits. Each
list maintains its own sorting and filtering.

**G11 — Process Inspector.** Let users open independent inspectors for
multiple processes. Title each targeted inspector tab with the process name.
Show executable path, arguments, environment, resident
set size (RSS), shared memory and other available statistics. Preserve these
details in history after exit, subject to retention and access controls.
Distinguish unavailable or inaccessible values from measured zero.

**G12 — Sensitive metadata.** Generate a dedicated key pair automatically on
first use. Store the private key in the user's OS credential store. Use the
public key to encrypt sensitive process metadata, including arguments and
environment variables, before any persistence, even when unattended. Keep
plaintext out of database files, journals, indexes and logs. Only an
authorised viewer may decrypt with the private key. Prompt for unlock only
when the credential store is locked. If a required key is unavailable, report
the affected fields as unavailable and never fall back to plaintext storage or
disclosure.

**G13 — Process control.** Clearly distinguish live targets from historical
records. Disable actions on history. Before acting, verify the machine,
process identity beyond PID and current permissions. Reject a stale target
even if another process has reused its PID. Report permission failures. Offer
graceful termination where the OS supports it. Request exit and Force terminate
each require a separate confirmation dialog naming the verified process, PID and
action. Keep the original controls in place and default to Cancel. Never escalate
automatically.

## History retention

**G14 — Limits and expiry.** Use configurable time buckets, starting with
one hour. Allow a maximum age, a maximum storage size or both. Expire the
oldest buckets first whenever either configured bound requires it. Track
logical expiry separately from physical disk usage. New queries must exclude
expired data while existing readers remain safe.

**Required storage layout.** Share one database across new recordings.
Commit the full schema on Main before creating the first bucket. Give each
machine a named history folder and each bucket its own overlay directly
under Main. The current directory must be queryable from each overlay.
Commit recording progress with the sample in the active overlay.
A retained bucket must survive
removal of every earlier bucket. Publish its handle ID in the live directory
after the baseline commits. Readers must be able to navigate across buckets,
respond to withdrawal and finish already pinned reads. The directory may
use named folder entries. Expiry must remove the entry from discovery.

**Required Gyldan capability for reclamation.** Retire expired handles and
defer deletion until every client has released the handle, including readers
in other processes. The storage provider must prevent new opens during
retirement and protect all remaining references. This capability is pending.
A live directory notification is advisory and cannot prove that all clients
have closed the handle.

**Dependency constraint.** Gyldan Shared requirement SHR-72 in
`gyldan-shared` (`dev-docs/REQUIREMENTS.md`) retains journal history.
The `close_handle` path in `gyldan-shared-py` (`src/gyldan_shared/core_provider.py`
and `native/core_provider.h`) establishes handle closure only. A query that
omits expired records proves neither durable deletion nor freed disk space.

## Proposed acceptance checks

Use these scenarios to verify the numbered requirements.

| Requirements | Check and expected outcome |
| --- | --- |
| G1 | Install the package in clean environments on every target, including the Pi. Exercise headless and desktop startup. Verify PyPI installation with an authorised release. |
| G2, G3 | Run both plugins with Qt 6. Verify that actions and lifecycle code stay independent of widgets and the headless collector runs without Qt. |
| G4, G11 | On Qt 6, dock and undock two lists and two inspectors. Change one list's sort and filter. Verify independent state, GRIP updates, system totals and per-process values against a known workload. Inspect an exited process and inaccessible fields. |
| G7, G8 | Start a monitor without panels. Attach multiple readers and exercise supported independent writers. Reopen history after restart. Verify view-only starts no collector, closing a panel preserves monitoring and closing the combined UI stops only its own monitors. |
| G6, G9, G10 | Select local and remote sources from stored `Machine` settings. Simulate SSH with real TAUT frames and verify local persistence. Check preinstalled and opt-in setup paths, including fallback. Interrupt and restore the stream. Verify increasing retry delays and a visible history gap. Repeat on an authorised remote host. |
| G5 | Benchmark representative workloads at one sample per second on each target, including Raspberry Pi. Sum CPU time across participating processes per host, divide by elapsed time and multiply by 100. Compare headless and combined totals with their strict limits. |
| G12 | Inject a fake secret into arguments and environment. Check database files, journals, indexes and logs for plaintext. Verify first-use key creation, unattended capture, authorised recovery, locked-store prompting and safe failure with unavailable keys. |
| G13 | Use disposable processes to test graceful exit, refusal, cancellation and confirmation of both actions. Check historical selection and denied permission. After target verification, simulate PID reuse while confirmation is pending. Confirm and verify that the stale action fails, the replacement survives and no automatic escalation occurs. |
| G14 | Verify sibling handles and independent baselines across rotations with age alone, size alone and both limits. Navigate across handles and verify live directory withdrawal with multiple readers. Hold a snapshot across expiry and let its query finish safely. Verify oldest-first exclusion for new readers and for a fresh query outside the snapshot from the same viewer. Reopen the store and measure data and journal space separately before and after reader release. |

## Proposals and open decisions

- **Startup and remote operation.** Decide which monitors start at launch
  and how to handle duplicates and collector version mismatches. Define how
  to authorise and transport remote process actions.
- **Measurement.** Agree on representative process counts, activity, view
  count, benchmark duration and how to assess remote costs across hosts.
  Evaluate existing native-backed libraries before choosing a collector.
  Capturing process details on discovery and change could reduce overhead.
- **Retention.** Define the clock and cutoff for partial buckets, rotation
  after a crash and handling of late samples. Decide what counts toward the
  size limit and what to do when pinned data or retained journals prevent
  immediate space recovery.
- **Optional enhancements.** Consider 100 ms bursts with triggers and
  duration to be decided, background monitoring after UI exit, boot startup,
  side-by-side machines, selection following or pinning, process trees,
  graphs and priority adjustment. Suspend and resume are outside scope.
- **Future tools.** A shared timeline could align recorded data across tools.
  Other ideas include logs, services, network activity, large-file and disk
  usage analysis, a terminal and a code viewer.
