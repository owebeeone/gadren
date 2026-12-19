# Local Glade assistance

The optional **Glade Assistance** tool runs in Gadren’s Gryth desktop.
It uses a dedicated Python Glial supplier over WebSocket. The existing
glial-assistance-mcp server talks to the same Glade node over its own
connection. The MCP client uses stdio. No plugin or connection starts
during ordinary desktop or headless use.

Use a trusted local development machine. The tool expects a private host
configuration and a loopback node. Only open files produced by a trusted
host. Client names are self-reported. Do not grant an unexpected request.

## Prepare the local checkout

Use CPython 3.12 and the usual Gadren native build prerequisites. Have the
Glade node built and the existing bridge checkout prepared with Node and tsx
according to the bridge README. From the Gadren repository, set GRIP_WZ,
GLADE_WZ and CHOP_WZ to your three workspace directories. They may be
separate from the Gadren implementation lane.

```sh
uv venv --python 3.12
source .venv/bin/activate
uv pip install '.[desktop,test]' "${GRIP_WZ}/glial-py[grip,live]"
export GLADE_NODE="$GLADE_WZ/glade/node/target/debug/glade-node"
export WIRE="$GLADE_WZ/taut/corpus/glade.ir.json"
export ASSISTANCE="$GLADE_WZ/glade-decl-ts/src/assistance/assistance.ir.json"
export BRIDGE="$CHOP_WZ/glial-assistance-mcp"
export RUNTIME="$(mktemp -d)/gadren"
```

This uses the local Python Glial checkout. The default desktop installation
does not depend on it. For the optional live test run
`python -m pytest -q tests/test_assistance.py` with the variables above.
It creates its own temporary home and random loopback port.

## Run

Start the host from that shell. Choose an unused port with `--port` if
9199 is taken. Wait for the node to start listening.

```sh
python tools/assistance_host.py host "$RUNTIME"
```

The helper calls the bridge’s provisioner, copies the two wire schemas,
and starts the real Glade node with an isolated GLADE_HOME. It prints
the configuration path. Each launch requires a fresh directory. Keep its
allocations intact. A failed connection also consumes a route.

In another shell in the repository activate the same environment. Replace
the config path below with the printed path, or paste it into the tool.

```sh
source .venv/bin/activate
GADREN_ASSISTANCE_CONFIG="path/to/host/config.json" gadren desktop --metrics-only --plugin assistance
```

Open **Glade Assistance** from the Gryth tools menu. The source is the live
recording opened at desktop startup, independent of history navigation.
Wait for a sample. The default share contains only `sampleSequence`.
Optionally choose **Include system CPU** for `systemCpuPercent`. Connect
and note the generated session label. No recording name, host, process
row, PID, command, environment or file path is projected.

Configure the MCP client to launch the following command over stdio with
BRIDGE set to the prepared checkout and RUNTIME set to the same directory.
For clients without shell expansion use the full interpreter and script
paths, followed by the arguments `bridge` and the runtime directory. The
helper replaces itself with the existing server.

```sh
python tools/assistance_host.py bridge "$RUNTIME"
```

1. Call `listSessions` and match the displayed label. Use its sessionKey
   in `requestPairing`. Old advertisements can remain in the list.
2. Check the requesting client in Gadren. Choose **Decline** or **Approve
   read-only access**. Requests expire within a minute.
3. Call `pairingStatus` with the returned token. Only after acceptance,
   call `readState` with that token. Its payload.state changes as samples
   arrive. The supplier has no write actions or execution capability.
4. Choose **Stop sharing** before changing the path or fields. A new
   connection needs fresh pairing. Closing the tool or desktop, loss of a
   live source, collector epoch change and node disconnect revoke access.
   Each tool tab has its own session. Approval lasts at most five minutes.
   The status shows the local decision, not proof of an attached client.
5. Stop the client and node after use. Keep the private runtime directory
   out of source control. Remove it when no longer needed. Omit
   `--plugin assistance` to return to ordinary Gadren use.
