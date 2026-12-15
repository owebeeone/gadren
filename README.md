# Gadren

Start with the [draft requirements](dev-docs/REQUIREMENTS.md).

This repository contains an early Python scaffold. The desktop and Gryth
plugin entry points reference a module that has yet to be implemented.
There is no working Task Manager UI or published Gadren release here.

The headless experiment can emit a single binary TAUT snapshot. In a Python
3.12+ virtual environment, run these commands from the repository root.

```sh
python -m pip install -e .
gadren collect --once > snapshot.bin
```

The file contains real process information. Keep it private.
