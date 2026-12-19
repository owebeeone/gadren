# Gadren Design

**Draft for review · 16 December 2026** · [Accepted
requirements](REQUIREMENTS.md) · [Design brief](GadrenDesign-ReviewBrief.md)

A monitor records a machine once. Any number of views can then ask what
changed, including after a process has exited. A slow window can skip a
redraw. A recorder cannot skip a delta and still claim continuous history.

**Decisions.** G1–G14 govern the product. The operator also chose bundled,
platform-specific capture plugins and a full snapshot on each connection
followed by incremental updates. Python Gryth tools remain independently
extensible. Everything below that goes beyond those decisions is a proposed
design or validation step. Names describe roles and records, without freezing
a CLI, extension ABI or wire schema.

## 1. From the OS to the desktop

```text
Monitored host                  Local monitoring machine
OS → bundled capture plugin
   → headless collector ──────→ monitor → protected Gyldan transactions
       local pipe or SSH/TAUT                    ↓
                                  live queries and historical reads
                                                 ↓
                                  GRIP → Gryth tools → PyRolyze
```

Use the same TAUT stream on a local pipe and SSH initially. This isolates
native faults and gives both paths the same recovery tests. Include the
cost of that choice in measurements. A local in-process adapter is an
option if profiling justifies it, subject to the same batch contract.

**Ownership (G6–G10).** One installed `gadren` program has three modes.
Combined mode is the default. The user starts monitors independently of
panels. Closing the application stops its own monitors by default. A
monitor-only process keeps recording through viewer exits. View-only opens
readers without starting collection. Opening, moving or closing a panel
only changes its subscriptions. An explicit stop cancels reconnects,
finishes or abandons the current transaction safely, closes pipes, reaps
owned children and records the session end. An unexpected end leaves the
last committed sample visible as stale.

A stable local `Machine` ID selects configuration. A monitor run owns a
unique session for that machine. Each collector launch creates a fresh
epoch within the session. Keep separate sessions distinguishable even if
two monitors target the same host. Do not interleave their histories.
Startup selection and duplicate prevention remain open.

## 2. Capture plugins and the native boundary (G1, G4, G5, G11)

Ship the applicable capture implementations and a fixed platform registry
in each base Gadren wheel. No third-party capture discovery or separate
plugin installation. Keep GUI imports out of the collector. Each platform
adapter reports supported fields, identity strength and control capabilities.
It owns OS handles, enumeration and counter interpretation. The common
capture layer owns differencing and batching. Neither layer opens Gyldan
or knows about windows.

**Preferred experiment.** Compare a C++ extension using the CPython 3.12
limited API and `abi3` against the existing native-backed `psutil` path.
Gyldan Shared Python uses `USE_SABI 3.12` and `wheel.py-api = "cp312"`.
That is a packaging precedent. Test each OS, architecture and supported
interpreter separately. The ABI choice guarantees no CPU saving.

1. **Open.** A single collector worker creates a session with a monotonic
   schedule, requested counters, limits and cancellation signal. Select one
   bundled adapter. Report unsupported capabilities explicitly.
2. **Sample.** Enumerate once per tick. Read cheap counters in bulk where
   available. Retain compact identity and counter tables. Read richer
   details on discovery, on change indications and by bounded rotating
   rechecks where the OS lacks notifications. Record observation times.
   A cached observation never implies a fresh read. Short-lived processes
   or transient changes between observations can escape sampling.
3. **Return a batch.** Release the interpreter lock for native work without
   calling Python. Build changes in contiguous records and a bounded byte
   arena. Try TAUT-generated C++ codecs against Python golden bytes. Return
   owned immutable encoded chunks after reacquiring the lock, avoiding
   per-process Python callbacks. If generation cannot cover a type, measure
   one packed batch converted by the existing Python codec. Translate
   exceptions at the boundary and release buffers on every path.
4. **Stop.** Cancel outstanding reads, stop emitting, join the worker and
   close native resources once. A stuck isolated child can be reaped after
   a shutdown deadline. Invalidate its epoch before accepting another.

**Identity.** Use machine ID, boot identity, PID and an OS process birth
token at native precision. Validate identity across multi-step reads.
Reject mixed observations. If continuity is unprovable, use a temporary
observation ID, show uncertainty and disable control. Never join such rows
by PID alone. Reuse starts a new lifetime and CPU baseline. Compute process
CPU from differences in process CPU time over elapsed monotonic time, with
one busy core at 100%. Mark first, reset or invalid intervals unknown.
Report system CPU separately across the machine and memory in bytes.

## 3. TAUT protocol and recovery (G4–G7, G9–G12)

### Existing route and proposed messages

The prototype [codec](../src/gadren/protocol.py) encodes a complete
`Snapshot` as a TAUT `StreamPush` payload. TAUT's Python stream decoder
recognises that input. Its tool framing uses a little-endian 32-bit length
including the tag byte, then the tag and deterministic CBOR body.
The prototype caps a frame at 16 MiB. Its [feed](../src/gadren/feed.py)
keeps only the latest pending sample per tab. That last step would break
a chain of deltas.

Keep the framing and one-way producer role. Define a new Gadren TAUT schema
for the payload. The proposed startup message is a separate TAUT record on
stdin before sampling. It carries requested settings and the monitor public
key, with a bounded length and no ongoing command channel. Use a distinct
protocol selector at launch so a legacy snapshot cannot be mistaken for a
delta. TAUT supplies typed codecs and framing. Gadren supplies the following
semantics. TAUT Shape also has a `snapshot_delta` projection over SWMR with an
out-of-band refresh signal. This proposal uses a simpler fresh connection for
repair and assumes no automatic replay, acknowledgement or control RPC.

| Proposed record | Sender and meaning |
| --- | --- |
| `Hello` | Collector first. Protocol major/minor, collector build, fresh epoch, boot identity, interval, units and feature/field set. The monitor binds the transport to its configured machine and session. |
| `Batch` | Collector each tick, even with no changes. Epoch, sequence, base sequence, kind, capture wall and monotonic clocks, elapsed interval, enumeration status, system totals and process events. |
| `Full` | First batch, sequence 0, no base. Complete observed inventory with all available fields and explicit availability states. |
| `Delta` | Next sequence, based on the immediately preceding batch. Contains additions, field changes and confirmed exits. |
| `Add / Change / Exit` | Complete available row for a new identity, typed field patch for an existing identity, or confirmed end with observation time. |
| `Gap` | Local monitor record for an unobserved interval, with cause and boundaries. An individual denied field does not imply a transport gap. |

Use stable numeric field tags and explicit event kinds. A patch omits
unchanged values. A present field carries a value or a state such as
denied, unsupported or unknown. An empty value and zero are real values.
Loss of access clears the current value without erasing authorised history.
Confirm an exit by positive OS evidence or absence from a complete,
comparable enumeration. A failed or partial enumeration never proves
exit. Mark affected observations uncertain, suspend actions and request a
new complete baseline. A complete inventory can include inaccessible rows.

**Temporary observations.** Within each accepted batch, replace the entire
temporary subset atomically. Use ordinary additions keyed by epoch, sequence
and row ordinal for all currently unidentifiable processes. A temporary row
lasts one tick, even if the PID repeats. Keep old observations in history
without an exit event. If a known identity becomes unreadable, remove it
from the live set as uncertain when the temporary observation takes its
place. That PID match resolves display occupancy only. Never infer death
or carry values across the transition. When identity becomes readable,
send a complete addition with a new CPU baseline. Reject conflicting
current rows for one PID in the same machine snapshot.

**Version proposal.** Request a supported major at launch. Check `Hello`
before accepting samples. Reject incompatible majors, unknown required
features and ambiguous encodings with a diagnostic. Permit additive minor
fields only after cross-version codec tests show they can be ignored safely.
Never switch host or install software to repair a mismatch automatically.

### Receiver state machine

1. **Await baseline.** Reject deltas until a complete verified `Full` commits.
   Bind the epoch to the connection. Preserve source time for display and
   use local receipt time for retention. Order by session, epoch transition
   and sequence, never by comparing two machines' wall clocks.
2. **Apply.** Validate the entire batch before publication. Require the
   current epoch, next sequence and exact committed base. Validate identities,
   event legality, field masks and sizes. Stage changes against committed
   state. Publish the new cursor and records together. Advance the in-memory
   baseline only after confirmed commit. Ignore an exact duplicate of the
   last batch and discard callbacks from retired connections. Conflicting
   repeats, unknown targets or wrong bases invalidate continuity.
3. **Bound work.** Split a large logical batch into numbered TAUT messages
   with the same epoch, sequence and declared part count. Limit individual
   frames, total assembled bytes, counts and assembly time before allocating.
   Apply only complete ordered sets. Reject oversized input explicitly.
   Use bounded queues and pipe backpressure. The optional protocol 2
   Start tag 8 sets pending samples per stage (1–256, default 8). Reserve
   space before sampling. A full queue pauses sampling without losing
   sequence continuity. Resume from the actual capture time and preserve
   the source clock and wall time through delivery. Detect silence while
   awaiting data, excluding local commits. A change in transit lag while
   draining buffered samples is expected.
4. **Recover.** On loss, timeout, truncation, invalid sequence, partial
   inventory or failed application, mark the source stale and disable actions.
   Record the gap from the last good sample to the next baseline. If storage
   is down, expose the failure immediately and recover the boundary from
   the durable cursor when storage returns. A viewer also ages out a silent
   monitor. Retire the old connection and reconnect with increasing capped
   delays and jitter. Reset backoff after healthy delivery. Stop retrying on
   user stop. Surface configuration or permission failures for correction.
   A new full inventory replaces current state. Never invent exit times
   or CPU deltas across a gap.

**Freshness and backpressure.** Guard against both silence and buffered
old data. Allow 15 seconds for the handshake, then at least 15 seconds for
the first sample. After that allow N + 3 sample intervals of receiver wait
per batch, excluding local writes. Compare the source monotonic clock with
the monitor's monotonic clock at append. Track the smallest offset per SSH
epoch. If the offset grows by more than three intervals, publish delayed
status with the sample. Keep its local receipt timestamp and delta chain.
Timely progress can restore recording status without dropping the backlog.
An actual gap still requires a new baseline. This relative check cannot
establish absolute transit time before the first observation.

On initial attachment, resume and each update, a viewer checks the last
committed sample receipt time against the local monitoring clock and
deadline before showing live status. An old receipt is stale. If elapsed
time cannot be trusted, show unverified until timely sampling progress is
established. A delivered selection, unrelated commit or repeated cursor
never restarts the deadline. Recheck on a timer without waiting for a
database notification, and again before actions. Stopped, stale, gapped
and unverified sources cannot authorise actions.

**Worked example.** Machine M, session S, boot B. Times use the monitor's
clock. Letters denote birth tokens.

| Time | Input | Result |
| --- | --- | --- |
| 09:59:58 | E1/0 full, PID 42/A, RSS 20 MiB | Persist a baseline and protected details. First CPU reading unknown. |
| 09:59:59 | E1/1 base 0, 42/A RSS 24 MiB, add 51/C | Retain unchanged fields and record the complete new row. |
| 10:00:00 | E1/2 base 1, exit 42/A, add 42/D | Start the new bucket with independent state. A and D never share a CPU baseline. |
| 10:00:02 | E1/4 base 3, sequence 3 missing | Reject the patch. Show a gap and block actions. |
| 10:00:05 | E2/0 full, 42/D with environment denied | Resume with unknown CPU and a denied field. Leave 51/C's end uncertain. Ignore late E1 traffic. |

## 4. Gyldan storage and protection (G7, G9, G11, G12, G14)

### Logical schema

| Concept and key | Contents |
| --- | --- |
| `Machine(machineId)` | Local or SSH destination, install environment, collector version, monitoring parameters and retention settings. SSH owns credentials. |
| `Recording(name)` | Reference to the machine settings for this run, start time, machine folder and latest published handle. |
| `Session(bucket)` | Recording reference, status, active epoch, sequence, gap count, logical charge and last committed sample cursor. |
| `Bucket(sessionId, start, generation)` | Time range, storage locator, visibility, accounted size, format and last committed batch cursor. |
| `Sample(bucket, epoch, seq)` | Source and receipt times, system totals, availability and process change set. |
| `ProcessState(bucket, identity)` | Current row, observation times, metrics, availability and end evidence. Store a baseline plus changes for historical reconstruction. |
| `Detail(bucket, identity, revision)` | Protected field values, key identifier and observation time. References stay within the bucket. |
| `Gap(sessionId, start)` | Missing interval, reason and optional recovery boundary. Carry an overlapping gap into the retained range. |

New runs share one database in a catalog. The local machine and each SSH
destination have distinct folders. Each recording keeps its own configuration
snapshot, retention policy and sequence of buckets. Each bucket has a direct
overlay on Main. Commit sample data and its session cursor together on the
overlay. Main only needs a writer for directory and configuration changes.
Use one writer at a time per unit. Independent units may write concurrently.
Retry busy acquisitions within bounds. Reconcile uncertain commits against
the durable sample token and directory before retrying. A restart creates a
new recording. Earlier recordings remain readable.

### Encrypt before writing

On first use generate a dedicated key pair. Keep the private key in the
user's OS credential store and give the unattended monitor only the public
key for encryption. Bind the public key to the intended user and store.
Prompt for unlock only when locked. Never reuse SSH keys or silently replace
a lost key. If secure provisioning or encryption fails, retain only safe
metrics and explicit unavailable states. A viewer without an authorised
private key cannot decrypt.

Treat arguments, environment, executable paths and other sensitive metadata as
protected by default. Use a reviewed envelope encryption scheme with
authenticated field context and versioned key IDs. Encrypt before passing
values to any persistent API, including the journal. Restrict indexes to safe
identifiers and numeric fields. Keep plaintext in transient memory only,
including on the collector. Do not spool frames, log payloads or persist
decrypted UI state. Disable raw diagnostic dumps and test failure paths. Send
remote samples only over authenticated SSH. Restrict detailed capture to the
monitor channel, including for local collection. The prototype's redirectable
output is unsuitable for plaintext sensitive fields. Keep it redacted. For
detailed capture, provision the authenticated monitor public key over a
bounded startup message on stdin (local pipe or SSH) and seal sensitive values
before collector output. Verify protection before durable ingestion. Never
pass keys or sensitive data through command arguments. On key recovery,
resynchronise details even if the underlying values did not change.

### Rotation and retirement

Use configurable buckets starting at one hour. On the first sample of a
bucket, materialise a complete local baseline from validated state. Include
available protected details with bucket-local references, using independent
envelopes or copying ciphertext with its original authenticated context.
Keep the corresponding decryption keys for retained data. Replaying the
new bucket must never need an expired one. A process that exits on the
boundary needs a final identity record and retained details in the new
bucket if its exit is recorded there.

Apply maximum age, size or both, oldest first until both configured limits are
satisfied. Hide retired ranges from all fresh queries, even on an existing
viewer. Let already pinned snapshots finish safely. Track logical bytes,
pinned space and actual file usage separately. Report unmet limits and storage
pressure. If one sample alone exceeds a configured size limit, report the
unsatisfied policy and pause recording with a visible gap rather than deleting
the live baseline and continuing its deltas. Never delete database files
behind Gyldan.

**Required physical layout.** Commit the schema, including folder support,
and the Machine, Recording and machine folder on Main before creating the
first bucket. Each overlay sees the current directory while a pinned
snapshot retains the parent version at capture. Commit Session, Sample,
Process and ProcessMetrics together in the child. Materialise initial values
and boundary exits without referencing earlier buckets. A new bucket has new
record identities. Use the source boot, PID and birth token for continuity.

Publish the named Bucket entry only after the baseline commits. It identifies
the recording, handle, child sample and cursor. Each subsequent sample
advances only the child until rotation or expiry. Positions are local to a
recording. Add the child change number minus one to the bucket's first
position. Follow Sample.previous to skip status-only transactions. Use the
Session.version change index in each visible child for the slider and order
runs by receipt time, recording name and position.

Gyldan Shared opens change subscriptions by name and finds child overlays
by traversal. Gadren uses Gyldan's change monitor on a separate read session
to watch the retained handle list and active child's change number. A
directory notification wakes the monitor and the periodic check covers
missed events. The reader checks current folder membership before opening
history. A lost reply is reconciled against the sample commit token and
the recording's own entries, independent of other writers. An unpublished
child stays invisible to Gadren. Orphan reclamation remains pending.

At rotation, withdraw expired entries in the same main transaction that
publishes the replacement. Release stale child references after delivery.
Existing immutable snapshots remain valid. The root retains recording and
directory history even when bucket payloads can eventually be freed.

**Proposed Gyldan retirement protocol.** Persist a retiring state and reject
new opens or pins atomically with that transition. Account for direct
clients, cursors, snapshots, shared ancestors and other processes. A client
may hold multiple buckets. Notify watchers to release each retired handle
independently. Drain references, including crashed owners through a verified
liveness mechanism, before unlinking any handle storage. A retry after a
crash must converge on the same retired state. Never infer safety from a
timeout or from the disappearance of a folder entry.
No cross-handle atomic commit is assumed. Gyldan Shared SHR-72 retains
journal history. Closing a handle establishes no reclamation guarantee.
Safe retirement after readers release is an assumption to validate with
Gyldan. A hard physical cap remains unproven.

## 5. Views, SSH and actions

**Queries (G2–G4, G7–G8, G11).** Use `Catalog.open_changes` with a read-only
handle and `gyldan_core.graph.watch_selection` for current records. Gyldan
Shared Python tests demonstrate initial selection, updates and resume on
a named handle. Verify the chosen schema and provider versions. Use a fixed
read for historical reconstruction from the bucket baseline to the selected
sample. A fresh query resolves the current visibility generation first.
On a missed version or replaced handle, rebuild the selection from a fresh
read. Treat notifications as wakeups and committed versions as authoritative.

For every fresh read, intersect published visibility with the age cutoff
computed at query time on the monitoring machine. Exclude whole buckets
past the limit even if no writer has committed since monitoring stopped.
Schedule a local refresh at expiry for open subscriptions. Apply the same
filter when serving caches or reattaching. A query already pinned to its
snapshot may finish without restoring expired rows to a fresh view. The
precise treatment of a bucket straddling the cutoff remains open.

A query worker sends immutable results through Gryth's `ui_guard` to GRIP
on the UI thread. Check generation and version to reject late deliveries.
Share source subscriptions, with independent sort and filter state per
Process List and identity and time per Process Inspector. Merge consecutive
query changes before coalescing redraws or refresh from a full selection.
Render declarative PyRolyze components through Gryth using Qt 6.
Keep actions and lifecycle free of provider branches. Docking or moving a
window preserves state. Last unsubscribe stops the query, never the monitor.

**SSH (G6, G9, G10).** Use the configured host, SSH authentication and host
verification, no pseudo-terminal, binary stdout and sanitised diagnostics.
Use a fixed launcher and validated parameters. Keep host data out of shell
fragments. Prefer a preinstalled collector. Only with explicit user selection
create a dedicated remote environment using `uv`, with a virtual environment
and `pip` fallback. Verify the target and compatible version before use.
Report failure without modifying unrelated environments. Reconnect only to
the configured source. Never convert a retry into installation consent.

For an opted-in install, create a fresh, uniquely named environment in a
user-controlled location. Record its ownership and incomplete status before
installing packages. Publish it as selectable only after validation. Retry
in a new environment after interruption. Offer explicit removal of unused
Gadren-created environments only after rechecking ownership, location and
lack of active users. Leave preinstalled, changed or uncertain paths intact
and report them for manual inspection.

**Process control (G13).** Historical, stale or uncertain selections cannot
act. The executing host checks machine, boot, process identity, freshness
and permissions at execution. Bind the action to the verified OS process
where supported. Refuse if safe identity binding is unavailable. Request a
graceful exit where supported. Force requires separate confirmation naming
the exact target, followed by renewed verification. Never escalate or
retarget automatically.

Keep actions separate from the sample stream. A candidate remote design
uses a separately authorised SSH invocation with TAUT request and result
records carrying a request ID, target identity, session, epoch, action and
outcome. This is a proposal. Remote authorisation, freshness and replay
rules need agreement before enabling it. A missing result means unknown
outcome. Reconcile against live state and never retry a destructive action
automatically.

## 6. Evidence and decisions to resolve

These are source observations, not Gadren qualification results. Paths in
the following table are relative to the named repositories.

| Repository | Existing route to check |
| --- | --- |
| Gadren | [Sampler](../src/gadren/collector.py), [CLI](../src/gadren/cli.py), [packaging](../pyproject.toml) and the codec and feed above are prototypes. |
| taut and taut-shape-py | `src/taut/wire/codec.py` and `README.md` describe the schema codec and C++ generation. `src/taut_shape/tool/framing.py`, `src/taut_shape/stream/wire.py` and `src/taut_shape/snapshot_delta.py` establish the framing and delivery options. |
| gyldan-shared-py | `CMakeLists.txt`, `pyproject.toml`, `README.md`, `tests/test_changes.py` and `src/gyldan_shared/core_provider.py` show the limited API build, COW creation, live query tests and handle close. |
| gyldan-shared | `dev-docs/REQUIREMENTS.md` SHR-20–21, SHR-50–52, SHR-62 and SHR-72 define writer, reader and journal constraints. |
| pyrolyze-gryth | `README.md` describes portable views, docking and guarded UI delivery. |

Before implementation, prioritise decisions about startup and duplicate
monitors, supported version pairs, secure first-use provisioning on headless
hosts, safe process identity per OS and remote action authority. Define
detail refresh latency, queue and timeout bounds, late samples, clock jumps,
partial buckets and storage pressure policy. Agree on representative
process counts, churn, active views, measurement duration and remote cost
attribution before judging performance.

Optional later work includes 100 ms bursts with triggers and duration still
open, boot startup, background monitoring after UI close, side-by-side hosts,
pinning, process trees, graphs, priority changes and a shared timeline.
None is required to complete the following plan.

## 7. Proposed implementation plan

Each phase delivers a testable increment inside Gadren. Reference projects
remain unchanged. A failed probe calls for a documented result and a local
alternative or an explicit decision before expanding scope.

| Phase and scope | Inputs and main risk | Deliverable and exit check |
| --- | --- | --- |
| 1. Protocol fixtures (G4–G6, G10–G11) | Accepted requirements, TAUT codecs and prototype. Risk of ambiguous patches or unbounded reads. | Define the schema, limits, reducer and golden streams. Replay the worked example, duplicates, missing parts, denied fields, incompatible versions and corrupt frames. Verify no partial publication or false exits. Replay denied → denied → identified with possible PID reuse. Expect one live row, uncertain history and no CPU continuity. |
| 2. Capture experiment (G1, G4–G5, G11) | Phase 1 fixtures and native OS access. Identity quality and overhead vary by OS. | Build one bundled adapter and compare C++ batching with the prototype. Verify codec parity, PID reuse, change detection, cancellation, memory bounds and wheel import. Measure capture cost before selecting the boundary. Then implement remaining adapters or prove shared coverage. Require a working bundled capture smoke test on every G1 target before qualification. |
| 3. Protected recorder (G7–G9, G11–G12) | Phases 1–2, Gyldan and OS credential stores. Resolve first-use policy before real metadata. | Implement session ownership, key setup, encryption and atomic ingestion. Restart after interrupted writes. Probe arguments and environment with a fake marker across files, journals, indexes and logs. Verify authorised recovery, locked and missing keys, no plaintext and no duplicate batches. |
| 4. History and live queries (G7, G10–G11, G14) | Phase 3, Shared transactions and snapshots. Pinned storage and child discovery may limit physical rotation. | Deliver live selection, replay and retention. Rotate with a running process and an exit. Exercise age, size and both, concurrent readers and independent writers. Stop the monitor and cross an age cutoff without commits. A pinned query finishes while fresh queries in the same and newly attached viewers exclude expired data. Reopen without earlier buckets and measure physical space separately. |
| 5. Desktop and modes (G2–G4, G7–G8, G11–G12) | Phase 4 and Gryth. Risk of duplicate capture or stale delivery. | Run both plugins on Qt 6. Keep collection independent of the desktop. Dock and detach multiple instances. Verify independent filters, totals, historical inspection after exit, hidden protected fields and late updates. Test all three modes and monitor ownership on close. Attach hours after a crash, then make unrelated commits. Verify immediate and persistent stale or unverified status with actions disabled until fresh sampling. |
| 6. Remote monitoring (G6, G9–G10, G12) | Phases 1–5 and a compatible remote wheel. Version drift and disconnects can corrupt continuity. | Exercise installed and opt-in setup paths with a local SSH stand-in and real TAUT frames. Test fallback, interrupted setup, safe retry and removal without touching preinstalled or uncertain paths, bounded retries, fresh epochs and visible gaps. Verify on a separately authorised remote host before claiming support. |
| 7. Control (G13) | Verified OS identity and permission model. Remote policy is a separate decision. | Implement safe local actions and test with disposable processes. Cover historical refusal, denied permission, graceful failure, cancelled force and PID reuse during confirmation. The replacement survives. Require separate authority and lost-result tests before remote enablement. |
| 8. Platform and budget qualification (G1, G5, all integration checks) | Prior increments and agreed workloads. Include startup, churn, steady state and slow consumers. | Build and install wheels in clean environments for every Gyldan target, including Linux, Raspberry Pi Linux ARM64, Windows and macOS including Apple silicon. Exercise headless and desktop flows. Verify PyPI installation only on an authorised release. Record per-host CPU results against the limits below. |

At one-second sampling, sum participating process CPU seconds, divide by
elapsed wall seconds and multiply by 100. Include capture, transport,
encryption, Gyldan writes and, for combined mode, live queries and rendering.
Report remote and local costs separately. **Headless must stay below 1% of
one core. Combined must stay below 5% of one core.** Exactly 1% and 5% fail
their respective limits. A combined 1% is a stretch target only. Track missed
samples and UI responsiveness alongside CPU so dropping work cannot appear
to improve performance.
