"""Provision a private Glade runtime or launch its existing MCP bridge."""

import argparse
import os
import shutil
import subprocess
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Set BRIDGE to the prepared MCP checkout. See dev-docs/GladeAssistance.md "
        "for installation, gadren desktop --plugin assistance, pairing and cleanup.",
    )
    parser.add_argument(
        "mode",
        choices=["host", "bridge"],
        help="host requires GLADE_NODE, WIRE and ASSISTANCE. bridge serves MCP over stdio.",
    )
    parser.add_argument(
        "directory",
        type=Path,
        help="New runtime path for host, same existing path for bridge",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=9199,
        help="Host loopback port (default 9199). Bridge uses the host config.",
    )
    args = parser.parse_args()
    root = args.directory.resolve()
    config = root / "host" / "config.json"
    bridge = Path(os.environ["BRIDGE"]).resolve()
    node = shutil.which("node")
    if not node:
        parser.error("Node.js is required")
    cli = [node, "node_modules/tsx/dist/cli.mjs", "--tsconfig", "tsconfig.json"]
    if args.mode == "bridge":
        os.chdir(bridge)
        os.execv(
            node,
            [*cli, "src/cli.ts", str(config), str(config.with_name("glade.ir.json"))],
        )
    if not 1 <= args.port <= 65535:
        parser.error("invalid TCP port")
    binary = Path(os.environ["GLADE_NODE"]).resolve(strict=True)
    root.mkdir(mode=0o700)
    subprocess.run(
        [*cli, "src/provision-cli.ts", config.parent, f"ws://127.0.0.1:{args.port}"],
        cwd=bridge,
        check=True,
    )
    for variable, name in [
        ("WIRE", "glade.ir.json"),
        ("ASSISTANCE", "assistance.ir.json"),
    ]:
        shutil.copyfile(os.environ[variable], config.with_name(name))
    print(f"Gadren config file: {config}", flush=True)
    os.chdir(root)
    os.execve(
        binary,
        [
            str(binary),
            "--profile",
            "local",
            "--app",
            str(config.with_name("assistance.glade")),
            str(args.port),
            str(root / "data"),
        ],
        {**os.environ, "GLADE_HOME": str(root / "glade-home")},
    )


if __name__ == "__main__":
    main()
