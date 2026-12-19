# Gadren

Gadren is a desktop Task Manager and headless recorder. The Process List and
Process Inspector are separate Gryth tools. Gyldan stores recordings locally.
The same declarative PyRolyze views follow local and SSH sources through GRIP.

This is a local development build. PyPI publication, full platform qualification
and the CPU acceptance gates are outstanding. See
[implementation and measurements](dev-docs/ImplementationStatus.md).

See [local Glade assistance](dev-docs/GladeAssistance.md) for the opt-in Gryth plugin and MCP setup.

## Start here

From this repository, build for CPython 3.12 or later with CMake 3.26 or newer.
Use C++23 on Linux and Windows and C++17 on macOS. The base package runs headless. The desktop uses Qt 6.
Install the desktop extra to run the viewer.

```sh
uv venv --python 3.12
source .venv/bin/activate
uv pip install '.[desktop]'
gadren --metrics-only
```

In an already installed environment, start directly with `gadren --metrics-only`.
This records process names, IDs and resource use without reading arguments,
environment variables or executable paths. Use `gadren` to include protected
details. On Windows use the activation
script in the environment's Scripts directory.

- Scroll through every matching process with the wheel, trackpad or scrollbar.
  Filter by name or PID and click a heading to sort. A live update keeps your
  scroll position. Changing the filter or sort starts at the top.
  Drag the bottom scrollbar to browse additional sortable
  columns while PID and process name stay in view. Disk bytes, network
  bytes, packets and idle wake-ups here are recorded counters. An em dash
  indicates an unavailable reading. Parent PID and group ID describe the
  selected sample, so they can change when you rewind.
  CPU per process is expressed relative to one core. The system figure covers all cores.
  Each new Sample also stores `cpu_per_core` as an ordered Gyldan list.
  Index zero is the first logical CPU reported by the operating system.
  Each value is a percentage from 0 to 100 for that interval. Open the
  Sample inspector in Gyldan Admin to view the entries. Older recordings
  and collectors can lack this list. RSS is resident
  memory. A dash denotes unavailable data, including the first CPU interval.
- Click a process row to open its own Inspector. Its CPU and resident memory
  graphs show up to 60 consecutive samples for that process ending at the
  selected time. Hover for a value and timestamp. Click a reading to move
  the original Process List to that sample. If the list has closed, Gadren
  reuses another list for the same recording or opens one.
  CPU scales in whole cores,
  with a dashed 100% line when usage exceeds one core. Missing measurements
  leave gaps. A process with no verified start time shows only one sample.
  Open another list from
  the Gadren menu to compare two columns side by side. Each has its own
  filter, sort order, history position and scrollbar. Drag tabs to detach
  or dock them. Choose **Gadren → Settings** to change the theme or zoom.
  Gadren saves appearance changes immediately for the next desktop launch.
- **Gadren → Configuration** shows the catalog path and database name for
  the desktop's initial recording. Select either value to copy it. **Open in
  Gyldan Admin** starts a separate window on that catalog. Gadren looks for
  `gyldan-admin-gryth` and then `gyldan-admin` alongside Python or on `PATH`.
- **System CPU** and **Memory in use** show up to 60 machine samples ending
  at the selected observation. Memory in use is total minus available
  memory. Charts restart after a recording gap.
- Drag the history slider left to go back. Move it all the way right to
  follow the current session. For an exited process, go back in the list
  and select its earlier row. A gap marks a break in continuity. A stopped
  or silent monitor cannot authorise actions.
- **Request exit** asks a verified local process to terminate where supported.
  **Force terminate** stops it immediately. Each opens a separate dialog naming
  the process and PID. Cancel is the default. Closing the dialog cancels.
  Inspector tabs use the process name. Cancellation and
  errors never escalate. Historical, remote and uncertain targets are read-only.

## Manage machines

Open **Gadren → Machines**. Choose **Add machine** to save a local source
or an SSH destination such as an existing SSH alias. New profiles default to
metrics only. Leave both installation fields blank to use the remote login's
`PATH`. For a preinstalled copy elsewhere, enter its **Remote collector path**.
For a managed installation, enter only its environment ID.
**Save as…** copies the settings from an earlier recording. Gadren keeps the
profiles as Connection records on Main. Existing catalogs with an older
connection book continue to use it. SSH manages credentials.

Open **Gadren → Launcher** and select a machine.

1. Choose **Start monitor** to record a saved machine. This uses the existing
   collector and never installs software. Saving a profile alone makes no connection.
2. Choose **Process List**, **CPU Cores**, **System CPU**, **Memory in use** or
   **Graph**. Launcher selects an existing matching tab or opens one in the
   machine's Process List column, falling back to the Launcher's column.
   Each machine appears once, with a live monitor
   preferred over older runs. All local recordings share one timeline. Each
   distinct SSH destination has its own timeline. Use **Refresh** to pick up
   changes to the catalog or recording status.
3. Close a panel without stopping its monitor. Choose **Stop monitor** to end
   a recording started here. Closing the desktop stops the monitors it owns.

Edit a stopped profile or forget it without deleting recordings. In view-only
mode Launcher can open recordings. Monitor controls and profile editing are disabled.

## Record and revisit

The slider counts retained samples across recordings of the same machine in
receipt order. Use the small circular chevrons or the arrow keys for single
steps. A loading indicator stays visible while the previous table remains on
screen. A notice marks a change of recording. The right end returns to the
current feed. Browsing history never merges or rewrites recordings.

Open **Graph** and use the **Metrics** dropdown beside the time range to
compare system CPU, memory, disk reads and writes, and network bytes and
packets in each direction. Machine-wide I/O uses the operating system's
counters. Start a new recording to collect these fields. Older recordings
remain readable and leave those lines blank.

Choose **Graph process metrics** in an Inspector for the selected process's
60-sample history. Each tab has its own **Metrics** selection. Choose one unit for
a shared scale, two for left and right scales, or more for aligned plots.
Hover for readings at one instant. Click a reading to jump to that sample.
Disk, network, packet and wake-up rates use elapsed time on the monitored
machine. A missing counter, a reset or a new sampling session breaks the rate
series. Shared Linux namespace traffic stays separate from process traffic.

Open **CPU Cores** from the Gadren menu for a total above one chart per
logical CPU. The grid responds to the monitored machine and panel width.
All charts share a time range and a 0–100% scale. Hover for a value and
time, or click a point to inspect the matching Process List sample.
Missing readings leave gaps.

Click a preview to open its Gryth panel, or open **System CPU** or
**Memory in use** from the Gadren menu. A preview passes the machine and
history selection to the new panel. Each graph then navigates independently.
The time axis uses local receipt times. The CPU axis runs from zero to 100%
and the memory axis runs from zero to physical memory in GiB.

```sh
gadren monitor --metrics-only --count 30
gadren sessions --usage
gadren view
```

Omit `--count` for a continuous recorder. Stop with Ctrl-C. Another terminal
can run `gadren view` during recording. Use `--session NAME` with a session
from `gadren sessions` to select an older run. The default is the newest run.
Use `gadren monitor --from-session NAME` to start a fresh recording with a
trusted session's saved machine, SSH destination, environment and sampling
settings. This can connect to the saved host. It never runs setup.
Closing a combined application stops its own monitor. Closing a separate
viewer leaves a headless recorder running. Each launch creates a distinct
writer session. Opening tools never starts collection.

The record storage probe uses a fresh catalog under `.gadren/records` in
the user's home directory. It does not migrate previous recordings. Use
`--store DIRECTORY` consistently to select another private local catalog.
Keep its contents private. Use a one-second interval for routine monitoring.
For example, a one-day age limit and a 256 MiB logical limit can be combined.

```sh
gadren monitor --metrics-only --interval 1 --bucket 3600 --max-age 86400 --max-bytes 268435456
```

### Buffering delayed writes

Use `gadren monitor --interval 1 --buffer-samples 12` or
`gadren desktop --buffer-samples 12`. In **Machines**, stop the connection,
edit **Buffered samples**, save and start it again. The range is 1–256
pending samples per stage. New monitors and older settings default to 8.
`--from-session` reuses the recorded limit unless you override it.

A local recorder can queue N complete samples in addition to the one
being written. For example, at one second per sample, an empty eight-slot
queue can absorb eight more ticks while a commit blocks. SSH uses this
limit separately at the collector and receiver, with additional buffering
in the transport. Upgrade both ends for the full behavior. Older protocol
2 collectors can ignore the setting. Memory use grows with the limit and
the size of each inventory or delta.

When full, capture waits for space. Pending samples drain in sequence
with their original source timestamps. Capture resumes on a new cadence
without synthesizing missed ticks. A delayed viewer can still show stale
data. A stop or failed write can discard uncommitted samples. An active
system write must return or fail before its writer can shut down.
SSH detects EOF and malformed data independently. After startup it allows
N + 3 sample intervals of silence while waiting for another batch, excluding
time spent writing locally. A silent connection can therefore take longer
to time out with a large buffer.

SSH also checks how far the source clock has fallen behind since the
least delayed sample of this connection. Beyond three sample intervals,
Gadren records the backlog in order with status **delayed**. It becomes
eligible for live display again when the source catches up and receipt
time is fresh. This measures added delay within one connection. It cannot
detect a constant delay already present in the first sample.

### Inspecting recordings

Open the catalog directory in Gyldan Admin to see the native fields.
New recordings share one **gadren** database per catalog. Its **main**
handle owns the schema and a **Folder** per machine, labelled by SSH
destination or **Local**. Each launch adds a **Recording** with its own
settings and start time. Old databases remain readable alongside new
recordings without conversion.

To find the right data in Admin, select **main**, open **Folder** and
follow an entry for the machine and time you want. Each **Bucket** links
to its recording and links to its overlay by UUID in `handle_id`. Gadren uses a string on
standard Gyldan 0.0.0a15 and upgrades the field to a typed handle when supported. Open the
handle link in Admin to query **Session**, **Sample**, **Process** and
**ProcessMetrics**. A recording's `latest_handle` identifies its most
recently published bucket. Check **Session** on that overlay for its
current status. All overlays inherit the directory and schema from Main.
The next recording with an updated writer upgrades the existing Bucket
field definition on Main while preserving its stored UUIDs. Use matching
Gyldan builds for the recorders and Admin when opening the upgraded schema.

Each overlay starts with a complete baseline before Main publishes the
folder entry. Thereafter the sample, process updates and session progress
commit together in that overlay. Independent machines can record concurrently
without taking the Main writer lock on each sample. Gadren follows the
directory across rotations and combines retained runs for the same host.

Within a Gadren process, recorders, live queries, change monitors and
history readers share a native session per catalog and database. Each
reader takes committed snapshots. The final user closes the session.
A viewer on its own opens read-only. If recording starts later, existing
readers finish on their read-only session and new readers join the writer.
Commit recovery can also open a replacement while existing users finish.
Gyldan Admin runs in a separate process with its own session.

In each bucket, each process lifetime has a **Process** record for identity, name and
protected details, and a **ProcessMetrics** record that links back to it.
Gadren writes each available metric initially, then changes just the properties
that differ. An unavailable reading removes its previous value. Use the
record's Gyldan history to see when it changed. Reusing a PID creates a new
pair. `observed_at` is the first time the monitor saw this process in the
recording, in Unix seconds. It survives bucket rotation. `closed_at` is
when the monitor stopped observing it. **Sample** holds system counters and timestamps. Its version and the
process changes commit together. **Machine** and **Session** hold configuration
and recording state.

In Gyldan Admin, query **ProcessMetrics** on the current bucket with
`finished = false` for lifetimes active at that sample, or `finished = true`
for closed lifetimes. Closing a lifetime writes a final version of its metrics
record in the same transaction as `closed_at`. The last measured values remain
available for inspection. A closed lifetime can also mean that Gadren lost
track of the process identity. Only a confirmed exit sets `exit_version`.
A historical bucket reflects its own last sample. Recordings created before
the flag was introduced lack this field.

All times are in seconds. Both limits are optional and off by default. Each
applies to that recording. The logical byte estimate counts a complete
inventory at bucket boundaries and changes between boundaries. It excludes
database overhead. Every bucket starts with an independent baseline.
Between boundaries, unchanged metrics keep their existing versions. Limits
expire the oldest data first. A baseline larger than the size limit stops
recording. **Logical expiry does not reclaim disk space.** Shared journals
retain history. Removing a folder entry only withdraws that bucket from
Gadren. It can still be accessed directly in Gyldan Admin. Monitor free
space separately. `sessions --usage` reports
estimated retained bytes per recording. File lengths and allocated bytes
are for the entire database. The shared database totals repeat for every
recording in that database and should only be counted once.
See the [record storage measurements](dev-docs/ProcessRecords.md).

## Process counters

Inspect a process to see its operating system readings. The collector
resolves the account on the monitored machine. Kind, effective user ID and
account name are ordinary Process fields when available, including in
metrics-only recordings. Account names are visible to readers of the catalog.
The inspector shows a dash for unavailable values and preserves measured zeros.

The Process record also stores the observed parent process ID (`ppid`) and
process group ID (`pgid`) on macOS and Linux. Windows reports the parent ID
when available and leaves the group ID unset. Reparenting and changes of
group update the same Process record. The IDs describe the selected sample.
A PID may later refer to a different process. Older recordings omit both fields.

- On macOS, the native extension reports Apple or Intel architecture,
  cumulative package idle wake-ups, and bytes read from and written to disk
  where permitted. A single `nettop` process supplies per-process traffic
  summaries without endpoint details. These counters reflect the latest
  available report, may reset, and may lag the process sample. Absence from
  the report leaves traffic unavailable.
- Linux uses process I/O counters for disk bytes. Each process with a known
  network namespace links to one shared NetworkNamespace record per bucket
  and boot. Shared traffic sums interface counters including loopback once
  per namespace. Inspect the shared section for the number of observed
  processes and totals. Traffic is never divided among member processes.
- Windows records an account name when available. General process I/O totals
  cannot isolate disk traffic. Disk and network counters remain unavailable
  until a source can attribute them.
- GPU percentage and cumulative GPU time in nanoseconds have optional fields.
  Current collectors leave them unset pending a verified data source.

New recordings include these fields. Older recordings remain readable.
A monitor requests extended counters during the TAUT handshake. Older
monitors continue receiving the original field set.

## Protected details

On first detailed use, Gadren generates a dedicated key pair. The private key
belongs in the user's OS credential store. The catalog holds a public key and
its identifier. A collector encrypts sensitive fields in memory before they
enter TAUT or Gyldan. **Reveal protected details** asks the vault for the
matching private key. Hide the fields when finished. Avoid sharing the screen
or granting untrusted plugins access to the viewer.

If provisioning fails, monitoring continues with metrics only. If the private
key is unavailable, prior details remain encrypted. Preserve the catalog and
vault together. Unlock or restore the original credential and restart after
a provisioning failure. Deleting a key can make history irrecoverable. Process
names, timing, host aliases and resource counters remain visible in storage.

## SSH monitoring

Use only a trusted host with a verified SSH host key and working noninteractive
authentication. Gadren uses the SSH client and configuration, including aliases.
The monitor owns the local catalog. By default the remote SSH session must
find a compatible `gadren` on its command path.

```sh
gadren monitor --ssh user@hostname --metrics-only
gadren view
```

If the remote executable is outside that path, set `COLLECTOR` to its full
path on the remote host and run the following command.

```sh
gadren monitor --ssh user@hostname --collector-path "$COLLECTOR" --metrics-only
```

Use the executable itself, ending in `bin/gadren` for a POSIX virtual
environment or `Scripts/gadren.exe` for a Windows one. Windows accepts
drive-letter paths with either slash style. Use a path with only ASCII
letters, digits, dots, underscores, plus signs and hyphens between
separators. Spaces, traversal components, shell expansions and command
arguments are rejected. The remote command always uses the fixed collector
arguments. Saved profiles, retries and `--from-session` reuse that path.

If launch fails, check the status in **Launcher → Refresh**. Verify that
the SSH alias can authenticate without prompting and that the remote
login can run the selected executable. Configure any non-default key in
SSH or load it into your SSH agent. Gadren keeps remote stderr out of
the recording and uses local error messages.

For optional managed setup on a POSIX host with Python 3.12+, supply a trusted
Gadren wheel matching the remote platform and the local version. The following
commands use shell variables for the wheel path and the ID printed by install.

```sh
gadren install --ssh user@hostname --wheel "$WHEEL"
gadren --ssh user@hostname --environment "$ID" --metrics-only
gadren remove --ssh user@hostname --environment "$ID"
```

Setup transfers the wheel over SSH and checks its digest. It uses a fresh
virtual environment under the remote user's `.gadren-environments` directory,
with uv or, if uv is absent, venv and pip. The remote installer needs access
to compatible dependencies. Retry setup with a new ID after interruption.
Removal checks ownership, the recorded directory state and active use. It
refuses unverified paths. Stop the monitor before removing its environment.
Reconnects never install software or switch machines.

## Extend and verify

Trusted Python tool factories can register in `gryth.plugins`. Enable an
installed external factory by entry point name with `--plugin NAME`. See
[the bundled tools](src/gadren/desktop.py) and [views](src/gadren/views.py).
Plugins run with the viewer's permissions. Capture adapters ship in Gadren.

```sh
uv build
uv pip install '.[desktop,test,typecheck]'
python -m mypy
python -m pytest -q
python tools/measure_stream.py --seconds 30
python tools/measure.py --seconds 30
python tools/measure.py --backend qt6 --seconds 30
python tools/measure_panels.py
```

On Windows and Linux, the wheel build generates the native TAUT codec from
Gadren's protocol schema. Use `uv build --wheel -Ccmake.build-type=Release
-Cbuild.verbose=true` to inspect the optimisation flags. After the Python
handshake, a metrics-only SSH collector with all protocol features enabled
captures and streams batches in C++. The receiver decodes them in Python.
Protected details and older protocol feature sets use Python for transmission.
The collector never silently disables encryption to use the faster path.

For the optional native engine test, install GoogleTest and use an environment
with the build-time TAUT versions from `pyproject.toml`. The fixture replaces
the OS collector, clock and pipe with deterministic stand-ins.

```sh
cmake -S . -B build/native-tests -DGADREN_TEST_CAPTURE=ON -DCMAKE_BUILD_TYPE=Release
cmake --build build/native-tests --config Release --target capture_test
ctest --test-dir build/native-tests -C Release --output-on-failure
```

The type check covers the package, tests and benchmark tools. It uses the
installed Gryth and Gyldan sources and allows missing stubs for
psutil and TAUT. The checker is an optional development dependency.

The stream benchmark measures the collector subprocess over a local pipe,
excluding the receiver, SSH and storage. The headless recorder benchmark
includes protected fixture details and Gyldan writes. Both sample once
per second after warm-up.

The panel replay isolates viewer work using 12 logical CPUs and 930 synthetic
processes in an offscreen Qt desktop. It checks that the CPU Cores graph
advances at each step and reports CPU milliseconds per sample and per unrelated
desktop change. It excludes collection and storage.

Set `GADREN_TEST_WHEEL` to a matching built wheel to include the isolated
offline install test. It requires uv with the dependencies cached. The
performance probe uses temporary storage, live system counters, synthetic
protected details and an ephemeral key. It runs Qt offscreen by default.
See [requirements](dev-docs/REQUIREMENTS.md) and [design](dev-docs/GadrenDesign.md).
