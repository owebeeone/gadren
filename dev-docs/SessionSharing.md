# Sharing the recording database

Gadren now uses one native Gyldan session per catalog path and database in a process under normal recording conditions. This change covers the recorder, committed reads, history, change monitors and the machine directory. It leaves the database format, Gyldan, Admin and desktop providers unchanged.

Main edits still use the existing local writer lock. Each recorder owns its overlay and can transact independently. A shared native connection serializes individual calls. A committed snapshot keeps a reader from seeing the writer's staged values between those calls.

A viewer opened first gets a read-only session. When a writer starts, the existing readers can finish on that session. New users join the writer. If a commit result is uncertain, recovery uses a fresh session to check what was published. In both cases other users keep a valid session until their last lease closes. The change monitor stops its background thread before releasing its lease.

## Measurements on macOS

The comparison used Gadren at `6672c5f` and the updated release wheel, each in a fresh Python process with the same local Gyldan build supporting typed handle IDs. Footprint is the process physical footprint reported by macOS. It includes compressed or swapped allocations. Resident size also counts clean mapped files and should be interpreted separately.

| Workload | Baseline footprint | Shared footprint | Baseline segment mappings | Shared segment mappings |
| --- | ---: | ---: | ---: | ---: |
| Three readers of the same Pi recording | 642 MiB | 235 MiB | 138 | 46 |
| Three concurrent synthetic recordings with readers and change monitors | 230 MiB | 112 MiB | 42 | 12 |

The Pi probe retained three readers at once. Each read current metadata, opened the oldest bucket and read the first sample. All six serialized observations had identical SHA-256 digests, including all 238 rows. There were 46 distinct segment files at the time. The live catalog grows, so subsequent runs may cover different numbers of segments.

The second probe used three worker threads, 30 process rows per machine and 24 updates per thread across three buckets. Each worker waited for notifications and verified current and previous snapshots. All 72 samples matched. The shared build made zero additional database opens after creation. The 12 mappings cover 10 distinct segment files. Mapping counts and session counts measure different things.

These are isolated test process measurements. They do not predict the entire desktop footprint after hours of monitoring.

## Separate Gyldan follow-up

An allocation trace of a separate read-only process identified the mapped segment constructor. Gyldan Generations creates an allocation index with a pointer for each eight bytes of segment capacity. On this Mac a 4 MiB segment therefore has a 4 MiB index even when only one session is open. This explains the high cost of duplicate sessions. It does not establish a leak.

A follow-up for the next Gyldan alpha on main could evaluate a sparse or more compact allocation index and measure lifetime across bucket retirement. This is independent of Gadren session sharing and does not block it. No dependency changes were made.
