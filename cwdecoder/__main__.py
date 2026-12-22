import argparse
import asyncio
import sys

from rich.console import Console
from websockets.exceptions import WebSocketException

from . import tci
from .bands import FULL, PRESETS, DecodeRange
from .console import render
from .receiver import Receiver


def arguments(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Multi-channel TCI CW contest monitor")
    parser.add_argument("--url", default="ws://127.0.0.1:50001", help="TCI WebSocket URL")
    parser.add_argument("--rx", type=int, default=0, help="Zero-based receiver index")
    parser.add_argument("--rate", type=int, choices=tci.RATES, help="Requested IQ rate in Hz")
    limits = parser.add_mutually_exclusive_group()
    limits.add_argument("--range", dest="bounds", type=int, nargs=2, metavar=("FROM_HZ", "TO_HZ"),
                        help="Decode only carriers between these absolute frequencies, inclusive")
    limits.add_argument("--band", type=str.lower, choices=PRESETS, metavar="BAND",
                        help="IARU Region 1 CW preset, e.g. 40m, or auto to follow the receiver")
    parser.add_argument("--list-bands", action="store_true", help="Show CW presets and exit")
    parser.add_argument("--mark", type=int, action="append", metavar="HZ",
                        help="Pin a decoder at this absolute frequency in Hz (repeatable)")
    parser.add_argument("--manual", action="store_true", help="Start with auto scan disabled")
    parser.add_argument("--limit", type=int, default=50, help="Maximum decoder count (50)")
    parser.add_argument("--idle", type=int, default=30, help="Expire unpinned tracks after N seconds")
    parser.add_argument("--threshold", type=int, default=12,
                        help="Minimum signal above local noise in dB (3-100, default 12)")
    parser.add_argument("--max-wpm", type=int, default=40,
                        help="Ignore faster Morse (10-60, default 40)")
    parser.add_argument("--demo", action="store_true", help="Simulate three keyed contest stations")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="Print one spectrum (12 s in demo)")
    mode.add_argument("--seconds", type=int, help="Decode N seconds and print a snapshot")
    parser.add_argument("--cluster-port", type=int, help="Serve local DX lines on 127.0.0.1:PORT")
    parser.add_argument("--tci-spots", action="store_true",
                        help="Send confident CQ/TEST calls and repeated calls to the TCI panorama")
    args = parser.parse_args(argv)
    if args.list_bands:
        print("IARU Region 1 CW receive presets (Hz)\nauto        Follow all listed CW ranges")
        for key, preset in PRESETS.items():
            if key != "auto":
                print(preset.menu_label())
        parser.exit()
    try:
        args.decode_range = (DecodeRange.custom(*args.bounds) if args.bounds
                             else PRESETS.get(args.band, FULL))
    except ValueError as exc:
        parser.error(str(exc))
    if args.rx < 0 or any(hz <= 0 for hz in args.mark or []):
        parser.error("Use a nonnegative receiver and positive frequencies")
    if args.limit < max(1, len(set(args.mark or ()))) or args.idle < 1:
        parser.error("Use positive limits and allow enough decoders for all markers")
    if not 3 <= args.threshold <= 100:
        parser.error("--threshold must be between 3 and 100 dB")
    if not 10 <= args.max_wpm <= 60:
        parser.error("--max-wpm must be between 10 and 60")
    if args.seconds is not None and args.seconds < 1:
        parser.error("--seconds must be positive")
    if args.cluster_port is not None and not 1 <= args.cluster_port <= 65535:
        parser.error("--cluster-port must be between 1 and 65535")
    if args.demo and args.tci_spots:
        parser.error("Demo signals cannot be sent to a TCI panorama")
    return args


async def run(args: argparse.Namespace) -> int:
    receiver = Receiver(args)
    async with receiver.feed.serve(args.cluster_port):
        if args.once or args.seconds:
            console = Console()
            await receiver.receive()
            width = max(32, min(console.width - 6, receiver.spectrum.size))
            console.print(render(receiver.label, receiver.band, receiver.spectrum.read(width),
                                 receiver.rows, console.height, receiver.monitor.decode_range))
            return 0
        from .dashboard import Dashboard
        app = Dashboard(receiver)
        await app.run_async()
        if app.failure:
            raise app.failure
        return app.return_code or 0


def main() -> int:
    try:
        return asyncio.run(run(arguments()))
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, WebSocketException) as exc:
        print(f"cwdecoder: {exc or 'TCI connection timed out'}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
