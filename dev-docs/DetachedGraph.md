# Live updates in detached Graph tabs

The Gadren panel refactor changes only Gadren. Pyrolyze, its Qt6 provider, Gryth,
GRIP and Gyldan are reference dependencies. This finding concerns a separate
Pyrolyze runtime investigation.

## Reproduction

From the Gadren repository with the matching build installed, run both modes.

```sh
PYROLYZE_RUNTIME_MODE=transactional python -m pytest -q tests/test_detached_graph.py
PYROLYZE_RUNTIME_MODE=direct python -m pytest -q tests/test_detached_graph.py
```

The test records one sample in a temporary catalog, opens Graph, detaches it,
records a second sample and checks both readings before and after docking.
It exercises the Qt6 workbench offscreen.

## Observations

Transactional mode follows the second sample and redocks. In direct mode the
Qt callback reports an assertion in Pyrolyze's `_update_component_fiber`
in `runtime/direct.py` at `assert item.prepared_root.fiber is fiber`.
The detached graph can stop advancing. An equivalent live detach test on the
pre-refactor checkpoint `ce5de28` also hit this assertion. Docked graphs
continued to advance in both modes during the CPU Cores replay.

## Proposed follow-up

Trace component identity when Magic Tabs relocates a tab into a floating window,
particularly the prepared and reused child components in the shared mount host.
The mismatch is observed, but its cause is still unconfirmed. Reduce this to a
Pyrolyze regression case and verify live updates across detach and redock before
changing the runtime. This blocks reliable detached graphs in direct mode.
It does not block the Gadren component conversion or transactional operation.
