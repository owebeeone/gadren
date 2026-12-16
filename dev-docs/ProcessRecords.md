# Process records probe

16 December 2026, macOS on Apple silicon. The comparison uses Gadren
checkpoint `3138ffa` and a fresh catalog for the native record layout.
The storage comparison kept Gyldan, Gryth and the UI providers fixed.
The new default catalog is `.gadren/records` under the user's home directory.
Existing catalogs are left in place without migration.

These measurements predate per-bucket handles. New recordings use the
[handle layout](GadrenDesign.md#rotation-and-retirement). The results below apply to the
original single-handle probe.

Each process lifetime has a Process record and a linked ProcessMetrics
record. The first observation establishes the metrics. Subsequent samples
update only changed properties, including removal of unavailable values.
A new bucket alone creates no metric versions. A reused PID starts a new
lifetime. The sample and its process updates commit together.

## How to interpret the results

[G14](REQUIREMENTS.md#history-retention) has **no daily write or growth
limit**. A user can limit retained history by age, size or both. The oldest
buckets expire first when either configured limit requires it. The daily
estimates below help plan storage. The probe accounts for logical payload
size using a baseline per bucket and subsequent changes. This estimate
excludes database overhead. Logical expiry does not free journal or segment
space. A physical disk cap would require verified reclamation.

[G5](REQUIREMENTS.md) requires headless monitoring below 1% of one core at
one-second sampling. The new layout exceeded that threshold in this run.
A repeat measured 1.80% headless and 14.17% combined with one Qt process
list (transactional, offscreen, 911 processes). Both exceeded the respective
1% and 5% limits. These were 30-second metrics-only checks after four
seconds of warmup with no gaps. The Qt run included live delivery and table
updates. A visible desktop and direct mode still need separate measurements.

| Metrics-only measurement | Checkpoint | Process records |
| --- | ---: | ---: |
| Allocated after first sample | 4.17 MiB | 12.99 MiB |
| Allocated after 181 samples with reader | 5.11 MiB | 31.13 MiB |
| First commit elapsed, approximate | 8 ms | 729 ms |
| Mean subsequent append elapsed | 7.49 ms | 14.86 ms |
| Mean subsequent append CPU | 1.15 ms | 8.68 ms |
| Mean subsequent read CPU | 0.56 ms | 8.34 ms |
| Headless CPU, live | 0.56% | 1.85% |
| Allocated after 1,810 samples, writer alone | 30.14 MiB | 174.22 MiB |
| Of that, data segments | 20.08 MiB | 156.21 MiB |
| Of that, journals | 10.06 MiB | 18.00 MiB |
| Growth after initial allocation | 25.97 MiB | 161.23 MiB |
| Projected growth per machine per day | 1.30 GB | 8.07 GB |

## Method

- Replay the same 181 metrics-only samples at their recorded timestamps
  in fresh temporary catalogs. The trace covered about 910 processes and
  averaged 59 changed processes per update. Run checkpoint, probe, probe,
  checkpoint. An independent reader verified every reconstructed sample
  against the input with zero gaps. Timings separate startup from ongoing
  work and use process CPU time for the read and write intervals.
- For disk growth, repeat the trace ten times in one writer session with
  a continuous one-second clock. Compute the difference across each join.
  Measure allocated blocks on disk including journals. Subtract the first
  allocation from the closed catalog and scale 1,809 intervals to 86,400
  seconds. The resulting 6.2-fold growth ratio is workload specific.
  A full day of activity, retention cycles and compression remain untested.
- For headless CPU, run each live recorder for 30 seconds after a four-second
  warmup. Both had zero gaps. Live process activity can differ between runs.
  The installed probe also created a new 31-sample catalog with no gaps.
  All 42 packaged tests passed.

Run from the Gadren repository with the chosen build installed. Capture
once and reuse the private trace for both environments. It contains process
names. The replay commands create temporary catalogs.

```sh
trace_dir=$(mktemp -d)
python tools/measure_records.py "$trace_dir/trace" --capture 180
python tools/measure_records.py "$trace_dir/trace"
python tools/measure_records.py "$trace_dir/trace" --growth 10
```

## Follow-up findings

Most of the additional allocation was in data segments. Measure how much
comes from field values, versions and indexes before choosing compression.
The allocation breakdown alone does not identify which cost dominates.
A cold historical read took about 10 seconds for roughly 900 processes.
Profile cold snapshot reconstruction separately from incremental reads.

In an offscreen Qt check, Gyldan Admin discovered Process but its full
table did not reach live state within 120 seconds on the new catalog.
The check stopped before opening ProcessMetrics. This limits interactive
inspection in Admin. Gadren's own reader successfully followed the catalog.

### Gyldan Admin initial query

The delay reproduces through the native tracked graph query without the UI.
Two thread captures during Admin loading found the worker evaluating the
initial selection. In an isolated two-second native profile, 350 of 351
samples in tracked evaluation were inside the per-record change lookup.
With the catalog held at version 35, reading all nine Process properties
through committed pages took 281 ms for 938 records. This control omits
per-record change coordinates and live tracking.

| Native tracked selection | Time |
| --- | ---: |
| One full record | 261 ms |
| Five full records | 1.30 s |
| Twenty full records | 5.14 s |
| Five records with PID-only summary | 1.32 s |

The graph evaluator calls `instance_history` per projected record to get
the latest change in each layer. The engine's history cursor reconstructs
the timeline and reads transaction metadata repeatedly. Even a summary
pays this cost. At the measured rate 938 records could take about four
minutes. This is an extrapolation from subsets, not a completed table load.

A Gyldan follow-up could share timeline and transaction metadata across
the captured view and batch the last-change lookups. Compare results with
the existing history cursor on layered snapshots and verify incremental
updates after the first read. This issue limits Admin inspection but does
not block the Gadren storage comparison. No dependency changes were made.


## Follow-up verification

The local Gyldan alpha build batched last-change lookups. Offscreen Admin
loaded 938 processes in 0.68 seconds and 938 metrics in 0.60 seconds.
All 1,876 last-change coordinates matched the recorded transactions. A
30-second Qt run with that build used 4.50% of one core before the switch
to separate bucket handles.

A later Gadren test with three-second buckets delivered eight samples
across three independent handles with no gaps. The combined viewer can
reuse the recorder's current rows after verifying directory membership and
the committed child token. A separate reader reconstructs the snapshot.
A cold read of 920 synthetic processes with the separated schema took
about two seconds for the latest sample. Historical reads remain slower.
This affects initial and historical views and warrants profiling Gyldan's
schema and property lookups across layers. It did not prevent rotation.

Folder withdrawal, safe physical retirement and disk reclamation are
distinct. Gadren can withdraw entries and drop stale client references.
Two independent reader processes observed a size-triggered rotation and
excluded the expired bucket on subsequent reads. Their existing snapshots
remained readable. The storage service must still implement safe physical
retirement.

## History slider performance on macOS

An isolated read of the previous sample took 9.43 seconds before the
slider change. Reconstructing 1,066 Process and 1,066 ProcessMetrics
records accounted for 9.30 seconds. Only 57 record identities changed.
A native profile of the intermediate paged implementation showed
repeated field definition lookups inside the row loop. Gyldan could
reuse definitions for each concept in a fixed projection. Gadren can
already read its own stored scalar properties directly because none of
these fields uses schema defaults.

The slider indexes publications using Session.version, orders them by
receipt time and keeps the last 60 observed views per source. A cache
hit requires a retained, visible sample and the same commit token. A
panel worker can move in either direction by up to eight child changes
using the newer snapshot's change index and the requested snapshot's
values. Longer jumps and handle changes rebuild the base. These are
cache tuning choices. They do not change the retention policy.

On the same machine the new reader matched the reference samples and
exit sets at three selected positions. Isolated jumps took 0.94 to 1.43
seconds and incremental steps took 14 to 52 milliseconds. In a separate
offscreen Qt run with live collection, the first step took 0.18 seconds,
a jump back 400 observations across recordings took 1.58 seconds, and
the next step took 0.30 seconds. These single-run measurements include
request coalescing and UI delivery for the Qt run. They do not establish
an upper bound on a longer recording. Initial indexing and a first read
in a different bucket still incur work proportional to the available
history and the records in that bucket, respectively.

## Overlay reader findings

On macOS, a committed overlay snapshot followed a new Bucket on Main
through a graph selection and the History folder. The convenience
`records("Bucket")` call still returned the old count until the next
local child transaction. It reads at the child's local change number.
Gadren uses the folder and explicit publication cursor, so this does
not block recording. A Gyldan regression test should compare a scan
with a graph selection after a parent-only change and preserve the
version of each layer for live scans.

A separate read-only Gyldan Admin ProcessMetrics subscription received
several updates and then stopped with `unknown_change` in
`reader.snapshot(committed=True)`. The writer continued sampling.
This can interrupt the Admin display. Reproduce in Gyldan with a long-lived
overlay reader and a separate writer committing to child and parent in
succession. Check that committed snapshot acquisition refreshes every
layer consistently before resolving changes. The cause is unconfirmed.
