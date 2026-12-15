# Gadren

**Requirements draft completed on 16 December 2026 and ready for review.**
[Read the Gadren requirements](dev-docs/REQUIREMENTS.md) for the first Task
Manager scope, the Gyldan database decision and open retention questions.
Application development is paused for review.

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
