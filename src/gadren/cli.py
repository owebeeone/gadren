"""One application. Monitoring is independent of tool bindings."""

from __future__ import annotations

import argparse
import sys
from importlib.metadata import version
from pathlib import Path

from .feed import Monitor, serve
from .protocol import MAX_BUFFER
from .remote import collector_path, destination
from .store import Machine, default_store, sessions


def positive(value: str) -> int:
    n = int(value)
    if n <= 0:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return n


def main() -> int:
    p = argparse.ArgumentParser(prog="gadren", description="Gadren Task Manager")
    p.add_argument("--version", action="version", version=version("gadren"))
    p.add_argument(
        "mode",
        nargs="?",
        default="desktop",
        choices=(
            "desktop",
            "monitor",
            "view",
            "sessions",
            "collect",
            "install",
            "remove",
        ),
        help="combined desktop (default), headless recorder, viewer, list recordings, TAUT producer or remote environment management",
    )
    p.add_argument(
        "--usage",
        action="store_true",
        help="show logical and physical storage with sessions",
    )
    p.add_argument(
        "--store",
        type=Path,
        default=default_store(),
        help="local Gyldan catalog",
    )
    p.add_argument("--ssh", type=destination, metavar="[USER@]HOST")
    p.add_argument(
        "--wheel",
        type=Path,
        help="trusted Gadren wheel for the remote platform (install only)",
    )
    source = p.add_mutually_exclusive_group()
    source.add_argument(
        "--environment", help="managed remote environment ID printed by install"
    )
    source.add_argument(
        "--collector-path",
        type=collector_path,
        metavar="PATH",
        help="absolute remote path to a preinstalled gadren or gadren.exe (default without an environment: gadren on PATH)",
    )
    p.add_argument(
        "--from-session",
        help="start a new monitor using the saved Machine from this session",
    )
    p.add_argument("--session", help="session name for view (default newest)")
    p.add_argument(
        "--plugin",
        action="append",
        default=[],
        help="enable a trusted installed gryth.plugins entry point by name",
    )
    p.add_argument("--backend", choices=("qt6",), help=argparse.SUPPRESS)
    p.add_argument(
        "--buffer-samples",
        type=positive,
        help=f"desktop/monitor pending samples per stage (1–{MAX_BUFFER}, default 8 or saved value). The monitor negotiates this limit with collect.",
    )
    p.add_argument(
        "--interval", type=float, help="seconds per sample (default 1 or saved value)"
    )
    p.add_argument(
        "--bucket",
        type=positive,
        help="bucket duration in seconds (default 3600 or saved value)",
    )
    p.add_argument(
        "--max-age",
        type=positive,
        help="retained seconds (default unlimited or saved value)",
    )
    p.add_argument(
        "--max-bytes",
        type=positive,
        help="retained logical sample bytes (default unlimited or saved value)",
    )
    p.add_argument(
        "--metrics-only", action="store_true", help="skip keys and sensitive details"
    )
    p.add_argument(
        "--count", type=positive, help="stop after N committed samples (monitor)"
    )
    p.add_argument("--protocol", type=int, help="binary producer protocol version")
    args = p.parse_args()
    if args.buffer_samples is not None and (
        args.buffer_samples > MAX_BUFFER or args.mode not in ("monitor", "desktop")
    ):
        p.error(
            f"--buffer-samples requires monitoring and a value from 1 to {MAX_BUFFER}"
        )
    if args.collector_path and (
        not args.ssh or args.mode not in ("monitor", "desktop") or args.from_session
    ):
        p.error(
            "--collector-path requires monitoring with an explicit --ssh destination"
        )
    if bool(args.wheel) != (args.mode == "install"):
        p.error("--wheel is required exclusively with install")
    if args.mode == "collect":
        if args.protocol != 2 or sys.stdout.isatty() or sys.stdin.isatty():
            p.error("collect requires a version 2 monitor pipe")
        try:
            serve(sys.stdin.buffer, sys.stdout.buffer)
        except BrokenPipeError:
            sys.stdout = None
        except (ValueError, EOFError, OSError):
            return 2
        return 0
    if args.mode in ("install", "remove"):
        if not args.ssh or (args.mode == "remove") != bool(args.environment):
            p.error("install needs --ssh, remove needs --ssh and --environment")
        from .remote import manage

        try:
            return manage(args.ssh, args.environment, args.wheel)
        except (OSError, ValueError) as exc:
            p.error(str(exc))
    if args.environment:
        from .remote import check_id

        if not args.ssh or not check_id(args.environment):
            p.error("expected --ssh and a valid managed environment ID")
    if args.ssh and args.mode not in ("desktop", "monitor"):
        p.error("--ssh requires a monitoring mode")
    if args.count and args.mode != "monitor":
        p.error("--count requires monitor")
    if args.session and args.mode != "view":
        p.error("--session requires view")
    if args.interval is not None and not 0.25 <= args.interval <= 60:
        p.error("interval must be 0.25 to 60 seconds")
    root = args.store.expanduser().resolve()
    saved = Machine()
    if args.from_session:
        if args.mode not in ("monitor", "desktop") or args.ssh or args.environment:
            p.error("--from-session supplies the monitoring source and environment")
        if args.from_session not in sessions(root):
            p.error("unknown recording")
        from .store import Reader

        with Reader(root, args.from_session) as reader:
            saved, _ = reader.metadata()
        if saved.host:
            args.ssh = destination(saved.host)
            args.environment = saved.environment
            args.collector_path = saved.collector_path
    if args.mode == "sessions":
        for session_name in sessions(root):
            if args.usage:
                from .store import usage

                print(session_name, usage(root, session_name))
            else:
                print(session_name)
        return 0
    plugins = []
    if args.plugin:
        if args.mode not in ("desktop", "view"):
            p.error("--plugin requires a viewer")
        from importlib.metadata import entry_points

        for label in args.plugin:
            matches = tuple(entry_points(group="gryth.plugins", name=label))
            if len(matches) != 1 or matches[0].module == "gadren.desktop":
                p.error("select a unique external Gryth plugin")
            plugins.append(matches[0].load())
    monitor = None
    try:
        if args.mode in ("desktop", "view"):
            from pyrolyze.desktop import load_desktop_backend

            from .desktop import run

            load_desktop_backend("qt6")
        if args.mode == "view":
            names = sessions(root)
            name: str | None = args.session or (names[0] if names else None)
            if name is None or name not in names:
                p.error("recording unavailable. Run gadren monitor first")
        else:
            machine = Machine(
                host=args.ssh or "",
                interval_ms=round(args.interval * 1000)
                if args.interval
                else saved.interval_ms,
                buffer_samples=args.buffer_samples or saved.buffer_samples,
                bucket=args.bucket or saved.bucket,
                age=args.max_age or saved.age,
                size=args.max_bytes or saved.size,
                environment=args.environment or "",
                collector_path=args.collector_path or "",
                metrics_only=args.metrics_only or saved.metrics_only,
                machine_id=args.ssh or "local",
            )
            monitor = Monitor(root, machine, args.count or 0)
            name = monitor.start()
            if args.mode == "monitor":
                print(name, flush=True)
                while monitor.thread.is_alive():
                    monitor.thread.join(0.25)
                if monitor.error:
                    print(monitor.error, file=sys.stderr)
                    return 1
                return 0
        return run(root, name, plugins=plugins, view_only=args.mode == "view")
    except ModuleNotFoundError as exc:
        p.error(f"Missing {exc.name}. Install gadren[desktop] for Qt 6.")
    except KeyboardInterrupt:
        return 130
    finally:
        if monitor:
            monitor.close()


if __name__ == "__main__":
    raise SystemExit(main())
