# Headless recorder CPU profile · 18 December 2026

The baseline below uses Gadren `a2665fe`. See [Linux fix and repeat run](#linux-fix-and-repeat-run) and [Gyldan transaction profile](#gyldan-transaction-profile) for the follow-up.

## Full recorder baseline

Each run used one local collector, a temporary catalog, one sample per second
and a 30-second measurement after warm-up. All runs completed without gaps.
The protected workload uses the same synthetic process details and ephemeral
encryption key setup as [measure.py](../tools/measure.py). Real arguments and
environment variables were never collected. No viewer or SSH transport was in
the measured process. Both release wheels matched their installations, including
the native extension and all 47 Python modules.

| CPU as a percentage of one core | zt-dabeest | zt-rpi |
| --- | ---: | ---: |
| Release compiler flags | MSVC `/O2 /Ob2` | GCC `-O3` |
| Storage | ReFS, best-effort directory sync | XFS |
| Protected, instrumentation off | 6.20% | 12.65% |
| Protected, instrumentation on | 6.51% | 13.29% |
| Metrics only, instrumentation on | 5.63% | 12.81% |
| Protected, instrumented with frames retained for replay | 5.48% | 12.89% |

The G5 headless requirement is under 1% of one core, or 10 CPU ms per
sample. Both hosts miss it. These are separate live runs, so the differences
include workload variation. The direct encryption measurements below are a
better estimate of that cost than subtracting run totals.

## Where the CPU went

Mean CPU milliseconds per sample in the last run above. The thread subtotals
include the indented work shown in the following rows. Individual phases
exclude nested instrumented phases. The remainder covers unlisted work,
scheduling, measurement overhead and CPU accounting resolution.

| Phase | Windows, 508 processes | Pi, 240 processes |
| --- | ---: | ---: |
| **Full process** | **54.69** | **128.97** |
| **Capture thread** | **23.44** | **11.14** |
| Native inventory, delta and TAUT encoding | 18.95 | 6.45 |
| Python TAUT decode | 2.87 | 2.26 |
| Metadata encryption | 0.03 | 1.32 |
| **Writer thread** | **30.73** | **117.39** |
| Begin data bucket transaction | 8.04 | 6.86 |
| Set bucket properties | 10.21 | 23.97 |
| Create bucket records | 0.34 | 15.34 |
| Commit data bucket | 7.66 | 61.29 |
| Main directory commit | 0.74 | 1.15 |

The recorder [publishes a sample](../src/gadren/recorder.py) in a data
overlay, then publishes its committed version on Main. Times for database
operations include the Gyldan provider call and native work on the calling
thread. These measurements do not distinguish internal engine functions
or measure time blocked on storage. Linux uses the thread CPU clock. Windows
uses per-thread cycle shares scaled to each thread's CPU time because the
Windows CPU clock advances in coarse steps. The overall process CPU reading
is independent of those estimates.

## Matched replay

Each input was replayed twice in fresh catalogs, in opposite orders. Each
pass replays four warm-up frames and measures the next 30. Times cover
`Recorder.append` only, with collection, frame preparation and pacing excluded.
The same recorded machine counters are used in every variant.

| Mean append CPU ms per sample | Windows | Pi |
| --- | ---: | ---: |
| Original observations | 30.73 | 113.15 |
| Test identities for persistent zero-birth rows | 29.17 | 17.46 |
| Process and namespace values held fixed, machine counters still changing | 17.19 | 11.88 |

### Pi

All 29 persistent zero-birth rows were readable. A second check of Linux
process stat field 22 showed a start tick of zero for all 29, including
28 kernel threads. At the checkpoint, the [Linux adapter](../native/capture/linux/platform.h)
passed that tick through unchanged. The [engine](../native/capture/engine.h)
uses zero for an unknown birth and sends each such row as an addition.
The [writer](../src/gadren/records.py) closes the old lifetime and creates a
new Process and ProcessMetrics pair. That accounts for 58 of the observed
58.6 new records per second. The measured exit rate was only 0.3 per second.

Giving those rows stable identities **in the replay only** reduced append
CPU by 84.6%. This estimates the cost of replacing records. It does not
predict the full cost of collecting new counters or protecting details for
those processes. The replay used temporary identities only in a disposable catalog.

### Windows

The only zero-birth row in the follow-up check was PID 0. Its effect was
small. Of 113 bucket sets per sample, 46.6 were RSS, 33.1 process CPU, and
14.6 individual core values. Even with process values held fixed, appending
machine samples took 17.19 ms. A separate 40-call probe on this host measured
9.77 CPU ms per Windows process inventory call with a reusable buffer.
That probe excludes access checks, owner lookup and encoding.

## Linux fix and repeat run

Linux can report a real process start during tick zero after boot. The
[native parser](../native/capture/linux/proc.h) and [Python identity check](../src/gadren/collector.py)
now encode that tick as the largest signed 64-bit integer. The
[definition](../src/gadren/model.py) also feeds the generated native constant.
Other valid start ticks keep their original values. Zero on the wire still
means unknown and is scoped to a single observation. Boot identity and PID
remain part of the match. No catalog conversion is required.

| Protected, 30 s after warm-up on Pi XFS | Baseline | With fix |
| --- | ---: | ---: |
| CPU per core, instrumentation off | 12.65% | 4.17% |
| CPU per core, instrumented | 13.29% | 3.52% |

The installed release wheel for the test environment used GCC `-O3 -DNDEBUG`.
The Pi wheel suite passed 64 tests with two macOS-only skips.
The uninstrumented reduction was 67%. The 1% requirement is still unmet.
Live loads varied. The fixed instrumented run averaged 243 processes,
0 unknown additions and 0.3 total additions per sample. Capture took
12.50 CPU ms, including 8.65 ms native. Writing took 22.46 CPU ms,
including 4.45 ms starting the bucket transaction, 5.67 ms setting properties
and 6.59 ms committing. These are independent runs from the baseline replay.

### Separate finding about cold readback

The original qualification command failed its final live-view assertion.
For the repeat run, a temporary diagnostic printed the same process CPU
interval before verification and checked fresh committed session metadata
on both sides of the full read. The snapshot contained 273 processes,
including 29 with the new token. Its age was 1.02 s at read start.
Reading it took 53.81 s, exceeding the 3 s freshness limit. Over the same
interval the recording advanced from sequence 33 to 87 with zero gaps,
and the new head was 0.84 s old. The old snapshot correctly failed
`live()` at delivery. This blocks the standard end-to-end qualification
check, while the independent CPU interval and progress checks remain valid.
Profile snapshot retrieval and initial row projection separately before
changing the reader. The underlying reason for that delay is still open.

## Gyldan transaction profile

The [transaction fixture](../tools/profile_transactions.py) compares the
installed provider on both hosts. It prepares the same synthetic rows in
advance and uses fresh catalogs, four warm-up appends and one simulated
second per frame. Append tests measure 30 calls, including the usual
Sample and Main updates. Isolated tests measure 60 transactions on an
existing hourly overlay. The parent variant includes a one-property Main
update after each overlay transaction. All times below are CPU time on
the calling thread. Windows thread accounting is coarse.

| CPU ms per iteration | Pi | Windows |
| --- | ---: | ---: |
| Append, 16 processes, 0 changed fields | 6.63 | 4.69 |
| Append, 240 processes, 0 changed fields | 8.32 | 6.25 |
| Append, 240 processes, 16 changed fields | 12.65 | 7.29 |
| Append, 240 processes, 100 changed fields | 40.75 | 18.23 |
| Append, 500 processes, 100 changed fields | 46.79 | 21.88 |
| Append, 240 processes, 29 repeated unknown identities | 98.14 | 52.60 |
| Overlay, 240 processes, 0 changed fields | 1.79 | 2.60 |
| Overlay, 240 processes, 1 changed field | 3.18 | 3.39 |
| Overlay + Main, 240 processes, 1 changed field | 4.53 | 4.17 |
| Overlay, 240 processes, 100 changed fields | 36.12 | 16.67 |
| Overlay + Main, 240 processes, 100 changed fields | 36.95 | 17.19 |

With 240 stable processes, the Pi spent 8.32 ms per append even when
process fields stayed constant. Replacing 29 lifetimes every sample raised
that to 98.14 ms. With no churn, changing 100 fields added 32.43 ms.
The parent update accounted for roughly 1 ms of the isolated tests.

### Native measurements

A separate release build of the pinned Gyldan 0.0.0a15 provider used
temporary C++ timing markers. The following measurements come from real
30-sample recorder runs with synthetic protected details. The Pi had about
240 processes and Windows about 519. Nested measurements exclude the
time in their children. Section totals include their children. The markers
add overhead, so use the installed-provider fixtures above for comparisons.

| CPU ms per sample | Pi | Windows |
| --- | ---: | ---: |
| Writer thread total | 22.84 | 34.38 |
| Start overlay transaction | 4.51 | 7.85 |
| ↳ Acquire and open storage writer | 4.17 | 7.64 |
| Set overlay properties | 6.02 | 12.21 |
| ↳ Validate property and value | 1.09 | 4.19 |
| ↳ Resolve previous slot | 1.90 | 3.69 |
| Commit overlay | 6.52 | 9.12 |
| ↳ Write encoded slots into storage | 2.18 | 3.76 |
| ↳ Journal durability callback | 0.21 | 0.53 |
| Open Main storage writer | 0.16 | 0.13 |
| Commit Main | 1.45 | 0.82 |

**Opening the overlay.** In Gyldan Shared, `native_factory.h` in
`begin_admitted` retains a writer only for the public root. A child passes
through `before_write`, which calls `open_unit` in `native_open.h`, then
`open_candidate` in `native_store.h` opens the mapped space and starts a
generation writer. A second Windows trace with those stages separated
measured 4.35 ms opening the space, 2.36 ms starting its backend and
0.99 ms inspecting the catalog. Even an empty transaction on a fixed
parent spent 1.63 ms opening the space. Updating Main between writes is
unnecessary to trigger this work.

**Changing fields.** In Gyldan Engine, `Transaction::set` in
`transaction.h` calls `schema::validate_slot` and reads the old slot to
remember the original value. The live overlay averaged 32 sets per sample
on the Pi and 115 on Windows. Ordinary updates mixed with new records
cannot use the all-new scalar batch path in `apply`. Each effective write
goes through `model_layout.h` to encode and put a slot. Initialization
adds more slots than the number of explicit sets. Simulating 29 recurring
unknown identities generated 354 puts per sample, including new record
fields. The Windows trace spent 12.47 ms creating records and 9.58 ms
on puts in that case. Durable journal work was a small share of CPU
on the live runs. These clocks exclude time waiting for I/O.

**Next experiments, outside this fix.** First benchmark guarded reuse for
child writers, preserving exclusivity, recovery, replacement and parent
revision checks. Then measure caching validated property definitions and
batching ordinary updates while preserving original-value lookup, change
history and replay. These are optimization opportunities. Even eliminating
writer startup would leave capture alone over the Pi budget. No production
Gyldan source or installed provider was changed.

## Reproduction

Use a clean environment with the matching release wheel installed. Run
from the Gadren repository on Windows or Linux. Set the system temporary
directory to the volume under test. The probe retains replay frames in
memory and removes all temporary catalogs on exit.

```sh
python tools/measure.py --seconds 30
python tools/profile_headless.py --samples 30
python tools/profile_headless.py --samples 30 --metrics-only
python tools/profile_headless.py --samples 30 --replay
python tools/profile_transactions.py
```
