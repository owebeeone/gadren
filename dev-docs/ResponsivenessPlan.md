# Gadren responsiveness plan

**Status** — Implemented in Gadren with the approved Gyldan direct child lookup. Admin subscription changes remain a separate proposal. See [measurements and remaining limits](ResponsivenessResults.md). The goal is to show the selected machine or process immediately and avoid repeating queries for data already loaded, even when opening a second panel.

## What we know

| Observation | Evidence | Consequence |
|---|---|---|
| Launcher blocks before the first paint | On the Mac, six recordings for three machines shared 18 overlays. Reading profiles and recording identities together from Main took 147 ms. Reading metadata for the three stopped recordings separately took 13.47, 15.23 and 14.20 seconds, including 41.98 seconds in handle resolution. The diagnostic process peaked at about 5.6 GiB resident. | The measured 42.9 seconds is a reproduction of the synchronous work, not a stopwatch measurement of the user's click. The cost grows with history across machines. |
| A second Inspector can duplicate the first one's history read | In a temporary one-bucket recording, 61 readings one second apart fit an inclusive 60-second window. Both Inspector trend objects used the same live source with 60 recent views. Each requested the same one missing point and resolved the handle twice. The first trend was complete before opening the second. | A single missing point is enough to trigger expensive database work. A fixed increase to 61 would still miss faster sampling and longer ranges. |
| Reopening a historical row can bypass a cached view | In the same test, two workers requested the same previous version by recording and version. Each opened two readers and resolved two handles, even though that version was among the recent views. | The Inspector link lacks a timestamp. The worker looks for cache reuse only after opening readers and only for a timestamped request. |
| Admin has a separate issue | Gyldan Admin's child-handle worker checks the version and evaluates a full selection when it changes. Main uses tracked selection deltas. | Admin can repeat work unrelated to Gadren's panel opens. Benchmark this independently. |

The exact DaBeest click was not traced. The repeated work above is confirmed in the installed implementation. Neither the remote collector nor SSH is needed to reproduce it. The shared live process feed already uses committed publications or indexed record changes after its baseline. Keep that path.

## Order of work

### 1. Put measurements around the slow paths

Use the existing Qt desktop and machine fixtures and a read-only viewer on a representative recording. Measure click to first useful content separately from click to complete history. Record UI event-loop stalls, database opens, full handle traversals, records visited, history jobs started or joined, cache hits, peak resident memory, CPU and sampling gaps. Separate first open, second open while loading, repeated open after completion and reopen after the last Inspector closes. Use counts and durations without logging process arguments or environment data.

Reproduce with the Pi, DaBeest and Mac together. Include three stopped runs and at least 18 overlays. Repeat with Admin closed and open. Compare identical data, theme, zoom and runtime mode. Treat the measurements above as the initial baseline.

### 2. Make Launcher and Machines independent of history size

- Render the panel shell and known live machines immediately. Load the small directory asynchronously once per catalog. Read Connection, Folder, Recording and machine references from one consistent Main snapshot. Keep legacy catalogs accessible.
- Share the resulting directory between panels. Refresh on relevant Main changes and explicit refresh. Show live status from the exact matching feed. Main alone cannot prove an overlay is live or stopped. Show unknown status until verified.
- Do not open any overlay to list machines. When a machine is selected, prefer its verified live recording. If necessary, resolve only that machine's candidates off the UI thread, preserving live-first ranking, retention and missing-recording behavior. Never fall back to the first machine on error.
- Reuse open views in their existing columns. Ignore results from obsolete selections or closed tabs. Keep the last usable content while refreshing.

**Check** — Opening Launcher, changing machines with fresh live feeds and focusing an open tool should each cause zero history traversals. Opening a saved-only machine must not start a collector.

### 3. Make a second Inspector reuse the first read

- Pass the exact selected observation from Process List to Inspector. Preserve the recording, sample version, receipt time and commit identity for a historical selection. A live click stays live. Show the current row and available graph points first. Do not wait for history indexing or load all processes to show a known row.
- Before queuing work, look up the observation in the shared timeline by recording and version as well as by timestamp. Validate the machine, commit and current retention visibility. Stage the same-source lookup once instead of opening both primary and target readers for the same recording. Apply drag coalescing only to uncached slider changes.
- Share immutable per-process metric points and outstanding reads between Inspector tabs and expanded graphs. Scope ownership to the desktop's catalog and machine. Identify a process by boot, PID and birth, and each observation by recording, bucket and committed sample. Without reliable identity restrict reuse to the verified observation or recording as appropriate. Never join on PID alone.
- Give each tab independent range, selection and navigation state. A second request should join overlapping work and request only uncovered intervals. Closing or scrubbing one tab detaches that consumer. Cancel underlying work only when nobody needs it. Discard obsolete callbacks.
- Cache compact metric values by observation with a measured byte budget and bounded eviction. Keep recently used values across Inspector close and reopen. Never cache decrypted details. Expiry, folder withdrawal, catalog change and shutdown invalidate affected entries and pending deliveries. Do not treat a transient failure as a permanent missing reading.
- Cover the full elapsed-time window at varied sampling rates. Use existing live rows, then request only missing ranges. Reuse the process-to-metrics link per verified bucket and lifetime. Preserve gaps, exit boundaries, clock resets and rate baselines. Show local progress only for outstanding work. Keep control actions gated by fresh identity checks.

**Check** — With a retained warm window, the second Inspector and expanded graph make zero additional historical reads. Concurrent requests issue one read per distinct missing range. A broader range loads just the difference. A deliberately evicted range may reload. Opening a second Inspector still allows an independent tab.

### 4. Bound cold history cost in Gadren

Reuse a worker-owned read session and resolved handle while the bucket remains valid. In the current chart reader, the metadata path already resolves the active handle before the metrics path resolves it again. Reuse that result. Avoid resolving unchanged children on unrelated Main updates. Coalesce timeline indexing by machine and read only the selected machine's recordings. Prioritize visible requests over full-history indexing. Limit concurrent cold loads and release idle handles so future physical deletion is not held up by the cache.

If only traversal is available, share one traversal within the read session, never one per point or batch. Keep native handles confined to the owning thread. Verify if native reads release the Python interpreter lock by measuring UI heartbeat during a cold read. Do not assume moving a call to a worker guarantees responsiveness.

**Check** — Compare 1, 18 and many overlays with the same requested sample count. Measure one-step rewind, one-minute, ten-minute, one-hour and All. Verify older snapshots against an independent read. If cold lookup still scales with unrelated overlays, report the slope separately.

### 5. Separate proposals for Gyldan and Admin

Only the Gyldan lookup was approved for this pass. Steps 1–4 are scoped to Gadren.

- **Gyldan Shared and Engine** — The installed named-handle API rejected a child UUID. The iterator builds the entire handle tree before yielding, and native sampling showed child enumeration loading storage metadata. Check for a supported targeted lookup in the current release. If missing, expose direct child resolution by ID within the open database, loading only required ancestors. Preserve access, snapshot consistency, retirement and reader lifetime guarantees. Test unrelated sibling count against lookup work. Making Python iteration lazy alone may still load native siblings.
- **Gyldan Admin** — Probe advancing a tracked selection on a committed child version before changing the subscription. Prefer a targeted change feed where supported. Retain a full baseline on first open and explicit resynchronization when continuity cannot be proved. Test a single changed row, untouched rows, parent-only updates, rotation and a missed revision. Verify edit conflict metadata matches the full query.

## Verification and release

Proposed engineering targets on the reference Mac, subject to measurement. These do not change the accepted requirements.

| Scenario | Proposed check |
|---|---|
| Launcher or Inspector with an active feed | First useful content within 100 ms at p95. Cold machine directory within 300 ms at p95 on the reference catalog. |
| Duplicate Inspector with retained history | Usable cached chart within 100 ms at p95. No duplicate read or loading flash. |
| Cold or long history request | First feedback within 100 ms, no database I/O on the UI thread, no UI heartbeat stall over 100 ms during backfill. Report completion time separately. |
| Correctness | No wrong-machine, stale, expired or PID-reused results. No lost updates attributable to opening panels. No unbounded memory growth during repeated open and close. |

Use at least 30 repeated interactions per warm scenario and report median and p95. Record cold starts separately. Compare slow and fast results point by point. Exercise rapid scrubbing, simultaneous tabs, closing while loading, disconnect, rollover, expiry, boot changes and same-PID collisions. Run packaged tests, Qt direct and transactional checks and static typing. Report CPU against [G5](REQUIREMENTS.md) separately from interaction latency.

Land and measure the Gadren changes in independent stages. Keep the existing reader as a correctness fallback for cache misses, always off the UI thread. No schema change, migration, recording reset or remote collector deployment is proposed.

## Code map

- [Launcher](../src/gadren/launcher.py), [machine directory](../src/gadren/machines.py) and [recording inventory](../src/gadren/history.py)
- [Tab subscriptions](../src/gadren/desktop.py), [Inspector links](../src/gadren/panel_state.py) and [Inspector controls](../src/gadren/process_inspector.py)
- [Timeline and per-tab requests](../src/gadren/timeline.py), [process history](../src/gadren/process_chart.py) and [snapshot reads](../src/gadren/reader.py)
- [Handle resolution](../src/gadren/recording_schema.py) and [overlay change tracking](../src/gadren/recording_changes.py)
