"""Desktop launcher and GUI-free entry point for SSH."""

import argparse
import sys
from threading import Event

from .collector import samples
from .feed import destination
from .protocol import write_snapshot


def interval(value: str) -> float:
    seconds = float(value)
    if not 0.25 <= seconds <= 60:
        raise argparse.ArgumentTypeError("Use 0.25 to 60 seconds")
    return seconds


def main() -> int:
    parser = argparse.ArgumentParser(prog="gadren", description="Gadren Task Manager")
    parser.add_argument("--ssh", metavar="[USER@]HOST", type=destination,
                        help="Run the installed collector over SSH")
    parser.add_argument("--backend", choices=("qt6", "tk", "appkit"))
    parser.add_argument("--interval", type=interval, default=1.0, help="Seconds per sample (default 1)")
    commands = parser.add_subparsers(dest="command")
    collector = commands.add_parser("collect", help="Write binary TAUT snapshots to stdout")
    collector.add_argument("--interval", type=interval, default=argparse.SUPPRESS)
    collector.add_argument("--once", action="store_true", help="Emit a single snapshot")
    args = parser.parse_args()

    if args.command == "collect":
        if args.ssh or args.backend:
            parser.error("--ssh and --backend apply only to the desktop")
        if sys.stdout.isatty():
            parser.error("Redirect binary collector output to a file or pipe")
        try:
            for snapshot in samples(args.interval, Event()):
                write_snapshot(sys.stdout.buffer, snapshot)
                if args.once:
                    break
        except BrokenPipeError:
            # Avoid flushing a broken pipe again at interpreter shutdown.
            sys.stdout = None
        except KeyboardInterrupt:
            return 130
        return 0

    try:
        from .desktop import run
        return run(args.backend or "qt6", args.ssh, args.interval)
    except ModuleNotFoundError as exc:
        extra = {None: "desktop", "qt6": "desktop"}.get(args.backend, args.backend)
        parser.error(f"Missing {exc.name}. Install gadren[{extra}] and its toolkit.")


if __name__ == "__main__":
    raise SystemExit(main())
