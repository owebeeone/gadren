# Gadren

Gadren is a desktop Task Manager and headless recorder. The Process List and
Process Inspector are separate Gryth tools. Gyldan stores recordings locally.
The same declarative PyRolyze views follow local and SSH sources through GRIP.

This is a local development build. PyPI publication, full platform qualification
and the CPU acceptance gates are outstanding. See
[implementation and measurements](dev-docs/ImplementationStatus.md).

## Start here

From this repository, build for CPython 3.12 or later with a C++17 toolchain
on macOS. The base package runs headless. Install the desktop extra for Qt,
or the tk extra with a Python that includes Tk.

```sh
uv venv --python 3.12
source .venv/bin/activate
uv pip install '.[desktop,tk]'
gadren --metrics-only
```

In an already installed environment, start directly with `gadren --metrics-only`.
This records process names, IDs and resource use without reading arguments,
environment variables or executable paths. Use `gadren` to include protected
details. Use `gadren --backend tk` to select Tk. On Windows use the activation
script in the environment's Scripts directory.

- Scroll through every matching process with the wheel, trackpad or scrollbar.
  Filter by name or PID and click a heading to sort. A live update keeps your
  scroll position. Changing the filter or sort starts at the top.
  CPU per process is expressed relative to one core. The system figure covers all cores. RSS is resident
  memory. A dash denotes unavailable data, including the first CPU interval.
- Click a process row to open its own Inspector. Open another list from
  the Gadren menu to compare two columns side by side. Each has its own
  filter, sort order, history position and scrollbar. Drag tabs to detach
  or dock them. Choose **Gadren → Settings** to change the theme or zoom.
- **Earlier** steps back one retained observation. **Latest** resumes following
  the session. For an exited process, go back in the list and select its
  earlier row. A gap marks a break in continuity. A stopped or silent monitor
  cannot authorise actions.
- **Request exit** asks a verified local process to terminate where supported.
  **Force terminate** stops it immediately. Each opens a separate dialog naming
  the process and PID. Cancel is the default. Closing the dialog cancels.
  Inspector tabs use the process name. Cancellation and
  errors never escalate. Historical, remote and uncertain targets are read-only.

## Manage machines

Open **Gadren → Machines**. Choose **Add machine** to save a local source
or an SSH destination such as an existing SSH alias. New profiles default to
metrics only. An environment ID is optional for an existing managed installation.
**Save as…** copies the settings from an earlier recording. Gadren keeps the
profiles as Machine records in the local Gyldan catalog. SSH manages credentials.

1. Choose **Start monitor** to record a saved machine. This uses the existing
   collector and never installs software. Saving a profile alone makes no connection.
2. Choose **Open process list**. Each machine appears once, with a live monitor
   preferred over older runs. All local recordings share one timeline. Each
   distinct SSH destination has its own timeline. Use **Refresh** to pick up
   changes to the catalog or recording status.
3. Close a panel without stopping its monitor. Choose **Stop monitor** to end
   a recording started here. Closing the desktop stops the monitors it owns.

Edit a stopped profile or forget it without deleting recordings. In view-only
mode the Machines panel can open recordings but cannot start monitors or edit
profiles.

## Record and revisit

**Earlier** steps through retained samples across recordings of the same
machine in receipt order. A notice marks recording boundaries. **History**
lets you enter a local date and time (`YYYY-MM-DD HH:MM:SS`) and **Go** to
the last retained sample at or before that second. **Latest** returns to the
current feed. Browsing history never merges or rewrites recordings.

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

The default catalog is the user's home directory under `.gadren`. Use
`--store DIRECTORY` consistently to select another private local catalog.
Keep its contents private. Use a one-second interval for routine monitoring.
For example, a one-day age limit and a 256 MiB logical limit can be combined.

```sh
gadren monitor --metrics-only --interval 1 --bucket 3600 --max-age 86400 --max-bytes 268435456
```

All times are in seconds. Both limits are optional and off by default. Each
applies to that recording. Buckets start with a complete snapshot. Limits
expire the oldest data first. A baseline larger than the size limit stops
recording. **Logical expiry does not reclaim disk space.** Shared journals
retain history. Monitor free space separately. `sessions --usage` reports
retained payload bytes, file lengths and allocated bytes where available.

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
A preinstalled compatible collector must expose `gadren` on the remote command
path. The monitor owns the local catalog.

```sh
gadren monitor --ssh user@hostname --metrics-only
gadren view
```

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
uv pip install '.[desktop,tk,test]'
python -m pytest -q
python tools/measure.py --seconds 30
python tools/measure.py --backend qt6 --seconds 30
```

Set `GADREN_TEST_WHEEL` to a matching built wheel to include the isolated
offline install test. It requires uv with the dependencies cached. The
performance probe uses temporary storage, live system counters, synthetic
protected details and an ephemeral key. It runs Qt offscreen by default.
See [requirements](dev-docs/REQUIREMENTS.md) and [design](dev-docs/GadrenDesign.md).
