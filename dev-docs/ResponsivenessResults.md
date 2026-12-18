# Launcher and Inspector responsiveness

Compared with Gadren checkpoint `e0e05fa` on an Apple silicon Mac. The [plan](ResponsivenessPlan.md) covers Gadren and the approved targeted handle lookup in Gyldan. Admin subscriptions, collection, schema and recording format stayed unchanged.

## What changed

- Launcher and Machines share a background directory read from Main. A verified live feed can open its tools immediately. Otherwise a worker checks the selected machine's candidates. Older catalogs can still supply their own machine records.
- Inspector and expanded process charts share metric points and outstanding reads within a feed. A second tab joins overlapping work. Closing one tab leaves work needed by another intact. Each tab keeps its own cursor and time range.
- History reuses up to 60 recent views and eight historical views, with an estimated 8 MiB budget per feed for shared counters. The cache distinguishes process lifetimes by boot, PID and birth, and samples by recording, receipt time and version. Historical links carry the commit for verification. Directory withdrawals invalidate cached history. The reader releases its session after one second idle.
- Gyldan checks direct membership before opening a child by UUID. A native test denies access to an unrelated sibling and checks that the requested handle can still be opened and reused. Older providers and nested legacy catalogs retain a traversal fallback.

## Qt replay

Three machine identities, six stopped recordings, 18 overlays, 63 samples per recording, 64 processes per sample. Each run used the same generated catalog, offscreen Qt and a read-only Process List with its feed and timeline ready. The directory can preload during startup. Each loop opened and closed Launcher, opened a new Inspector for the same process, waited for both 61-point series, requested the preceding sample and closed the Inspector.

Times in milliseconds, **median / p95** over 30 warm loops. The middle column isolates Gadren with the original provider. The last adds the Release native provider and matching handle wrapper while keeping the installed notification stack fixed.

| Interaction | Checkpoint | Gadren alone | With targeted lookup |
|---|---:|---:|---:|
| Machine picker available | 842.85 / 929.77 | 38.55 / 60.55 | 38.62 / 61.51 |
| Inspector row available | 67.06 / 93.23 | 62.23 / 72.34 | 61.23 / 64.93 |
| Inspector CPU and memory series complete | 312.23 / 331.07 | 62.26 / 72.37 | 61.25 / 64.96 |
| Previous sample selected | 538.15 / 570.00 | 0.18 / 0.23 | 0.17 / 0.21 |
| Longest interval between event pumps per loop | 842.84 / 929.77 | 62.35 / 72.46 | 61.34 / 65.16 |

Row and series times share a start. The seek ends when the correct historical version is selected. The harness inspects widget data and pumps Qt events. It cannot measure presentation to the display.

First interaction in each run, milliseconds, one observation per cell. This excludes application startup.

| Interaction | Checkpoint | Gadren alone | With targeted lookup |
|---|---:|---:|---:|
| Machine picker | 940.85 | 41.36 | 39.83 |
| Inspector row | 73.41 | 65.33 | 63.56 |
| Both chart series | 329.18 | 290.93 | 196.43 |
| Previous sample | 523.35 | 293.59 | 192.25 |

The first loop went from 12 database opens (eight on the UI thread) and ten full traversals to two background opens and zero traversals. Gadren alone needed two traversals. Across 30 reopens, both new configurations eliminated all 360 opens, 300 traversals and 30 metric batches. The checkpoint enumerated 5,700 handles over those repeated traversals.

Viewer CPU time per warm loop was 1,649 / 152 / 150 ms respectively. Maximum RSS sampled at loop boundaries was 440 / 546 / 221 MiB. These sparse readings can miss peaks. Gadren alone did use more resident memory in this run. Loop CPU includes UI dispatch and closing tabs. This replay does not measure steady monitoring CPU against G5.

## Cold lookup and range checks

Median of five fresh reads of 61 identical CPU values. Every other overlay belonged to an unrelated machine. The harness checked all values. File caches were left warm.

| Overlays | Checkpoint ms | Gadren alone ms | With targeted lookup ms |
|---|---:|---:|---:|
| 1 | 68.50 | 73.86 | 62.57 |
| 18 | 213.47 | 242.44 | 126.97 |
| 48 | 698.44 | 673.74 | 159.83 |

Opening the catalog and checking parent metadata still cost more with more siblings. Across 1 to 48 overlays the increase was 97 ms with targeted lookup and 630 ms at the checkpoint. The tests establish avoidance of unrelated child storage. They do not establish constant-time lookup.

A separate series check used 421 synthetic samples ten seconds apart across hourly buckets, a fresh feed per range and a second Inspector on the same feed. Every CPU and RSS point matched the generating sequence. Each second request started zero jobs with the new pair. Single observations below exclude Qt and initial indexing.

| Range | Readings | Checkpoint reopen ms | Paired first ms | Paired reopen ms |
|---|---:|---:|---:|---:|
| 1 minute | 7 | 52.70 | 46.71 | 0.032 |
| 10 minutes | 61 | 78.38 | 84.36 | 0.056 |
| 1 hour | 361 | 305.55 | 266.41 | 0.209 |
| All | 421 | 363.26 | 303.54 | 0.243 |

A read-only check on the Mac's three-machine catalog read six recording entries in 149 ms with traversal disabled. For one DaBeest process in a 507-row sample, preparing 60 points took 706 ms initially and 0.068 ms on reuse. The points were identical. This used the latest trend as a prepared index. It did not reproduce the original user click. Existing cumulative gap counts stayed at one for the Pi, two for DaBeest and zero for the Mac between checks. The running apps stayed open. No independent Admin on/off comparison was made.

## Reproduction and checks

Use a fresh directory for generation. Run these tools from this revision with the desired installed packages selected in each test environment. Keep the same fixture between builds by omitting `--create` on repeats.

```sh
python tools/benchmark_responsiveness.py build/replay --create 3 --count 30
for n in 1 18 48
do
    python tools/benchmark_lookup.py "build/lookup-$n" --create "$n" --count 5
done
```

The packaged Gadren suite passed 74 tests with four skips both on the benchmark configuration and on the matched Gyldan Shared and Core Python sources. Nine focused direct-mode tests passed on the benchmark configuration. Ruff and mypy passed. Gyldan Core passed 68 checks. The duplicate unoptimized Engine database run was stopped after the optimized test completed. The Engine database tests including sibling isolation passed with assertions enabled at `-O1`, along with database history and focused lifecycle and concurrency cases. Existing signedness warnings in the Engine model view required `-Wno-error=sign-conversion` in the test build. The benchmark provider used Release `-O3`. Gyldan Shared Python passed 364 tests with eight skips in the initial environment. Its remaining CLI test passed after installing the missing wheel entry point in the isolated environment.

## Follow-up measurement for an uncached Inspector step

The preceding Qt replay measures a repeated selection of the same retained sample. Consecutive *different* positions outside the recent cache take a different path. To reproduce, start 90 samples behind the current DaBeest version, read one baseline, then step back one sample five times within that bucket. Use the same HistoryRows throughout and include reader construction, metadata, the sample read with charts, and close. Repeat the six positions in one open read-only session. Compare the commit and full sample at every position.

In a 507-process recording the five steps took a median 441 ms with the current worker's reader lifetime. The median combined cost of opening the database and fetching metadata was about 295 ms. Reusing one session experimentally reduced the median step to 132 ms with identical commits and samples. Times exclude UI rendering. The initial jump took 3.73 s on the ordinary path, including 3.31 s building process rows. Within eight changes in the same bucket, the worker can reuse its row baseline and read deltas.

This is a performance opportunity independent of Inspector slider snapping. Consider reusing one reader on the history worker thread during adjacent steps, closing it on inactivity, withdrawal or recording change. A process-only projection could also reduce the cost of larger jumps. Preserve retained-sample validation, shared namespace counts and identity checks. Neither optimization was applied in the slider change.

The slider itself uses a background index of observation intervals. In a read-only probe with 19,875 positions for DaBeest, building the existing machine timeline from scratch took 65.8 s. Reading all intervals for a process spanning those recordings took another 7.7 s. Recent verified observations are available during indexing and the track fills by bucket. On a separate six-loop Qt replay, reopening the same Inspector still required zero additional database opens or history batches.

## Retained reader in the history worker

The slider checkpoint is `c8144ec`. During a burst of seeks, each panel's history worker now keeps one read-only session on its executor thread. Each uncached position still resolves a committed snapshot, directory visibility, retention and the requested sample identity. A new recording or invalidation generation requires a fresh reader. A failed or invalid read, tab close or one second of inactivity releases the session. Detached row values can still be reused after idle expiry.

### Consecutive positions

Both Release wheels ran on the same Mac against the same three recordings in the local catalog. Run the new harness with each package on the import path, once per recording.

```sh
python tools/benchmark_history_steps.py "$catalog" "$recording" 614 --count 30
```

The harness seeds the live context, times the first jump to version 614, follows each sample's previous link down to 584, then repeats 584. Timings run from submission through completion of the worker future. They exclude graph painting, remote collection and result hashing. Each row is one paired replay. The earlier five-step probe used a smaller catalog at a different time.

| Recording | Step median before / after (ms) | Step p95 before / after (ms) | Median speedup | First jump before / after (s) |
|---|---:|---:|---:|---:|
| DaBeest | 1,128.78 / 148.50 | 1,216.28 / 180.58 | 7.6× | 3.54 / 3.04 |
| Raspberry Pi | 944.70 / 65.06 | 968.01 / 67.53 | 14.5× | 1.70 / 1.64 |
| Mac | 862.59 / 161.38 | 1,037.04 / 290.19 | 5.3× | 4.25 / 4.04 |

Worker reader opens fell from 31 to one per replay. For each pair the digest matched across commit IDs, timestamps, samples including process and namespace values, exits and system trends. The repeat of the final position took under 0.03 ms in both builds. Cold jumps still need an initial process baseline. A pause longer than the idle timeout also incurs the cost of reopening the session.

### Qt replay control

On the same 18-overlay fixture described above, 30 repeat loops with each build used zero additional database opens and zero process history batches. Median / p95 repeated seek latency was 0.17 / 0.22 ms at the checkpoint and 0.17 / 0.21 ms with retention. Both runs used the same Qt provider. This workload exercises cached navigation and is independent of the consecutive-position improvement.

### Hourly rotation investigation

During the read-only checks, the local Mac recording in this catalog had stopped at version 3,517. The last receipt was 2026-12-18 15:59:59.857 local time, before the benchmark. The status was `storage or capture failed` with one published bucket. The remote recordings continued advancing. DaBeest had two gaps and the launch log contained two timeout messages. The Pi had no reported gaps.

The catalog contained new 16:00 overlays for the Pi and DaBeest. The Mac had no new overlay, even among unpublished handles. Its old journal was last modified at 16:00:01.835. The original monitor did not log the exception, so its exact cause is inferred from the timing and the reproduced failure.

Creating an overlay and publishing a directory entry both require the Main writer. At checkpoint `10ed932`, the ten acquisition attempts allowed 915 ms of sleep. A second session holding Main for 1.4 seconds reproduced a fatal `WriterBusy` at `create_handle` in 0.94 seconds. This failure occurred before the publication recovery loop. The capture retry path handled timeouts but did not handle this exception.

Gadren now serializes Main edits and child creation per Main handle within the process. The baseline and normal sample transactions still run on independent overlays. For an outside writer, child creation allows about five seconds of backoff for explicit busy responses. If those attempts are exhausted before the handle is created, the monitor records a gap and requests a fresh baseline. Other database refusals still propagate. The reader retry policy is unchanged.

In a temporary catalog with three concurrent writers simulating 237, 507 and 765 processes, nine buckets per writer produced 102 busy responses before coordination and zero afterward. Both stress runs completed, so the separate held-lease test is the deterministic failure case. A real Mac capture alongside two simulated remote feeds recorded 24 samples each across five short buckets with no gaps. The regression tests in [test_shared_directory.py](../tests/test_shared_directory.py) exercise three separate processes, coordinated and independent writers, and recovery from prolonged contention.

A final check used the normal 3,600-second setting and the real 18:00 boundary in an isolated catalog. The Mac collector and both simulated remote sources each recorded 24 consecutive samples. For all three, the new bucket began at version 11. Every sequence number was readable and there were no gaps or rejected handle creations. Separately, holding Main for 5.65 seconds produced one explicit `RotationWriterTimeout` gap and the monitor recovered with a fresh baseline.
