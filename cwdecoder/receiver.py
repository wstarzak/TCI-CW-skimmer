"""Feed a single monitor from either the radio or simulated contest traffic."""

import asyncio
from contextlib import aclosing

from . import demo, tci
from .bands import DecodeRange
from .cw import CWMonitor
from .model import IQBlock
from .spectrum import Spectrum
from .spots import SpotFeed


class Receiver:
    def __init__(self, args):
        self.args = args
        self.label = "DEMO" if args.demo else f"TCI RX{args.rx}"
        self.rate = (args.rate or 48_000) if args.demo else args.rate
        markers = set(args.mark or ())
        self.feed = SpotFeed(args.tci_spots)
        self.monitor = CWMonitor(markers, auto=not args.manual, limit=args.limit,
                                 idle=args.idle, min_db=args.threshold, max_wpm=args.max_wpm,
                                 on_call=self.feed.publish, decode_range=args.decode_range)
        self.spectrum = Spectrum()
        self.band = None
        self.rows = {}
        self.ready = False

    def set_range(self, selection: DecodeRange) -> None:
        self.monitor.set_range(selection)
        self.rows = {hz: text for hz, text in self.rows.items() if selection.allows(hz)}
        # TCI drains this same deque after yielding the IQ block.
        outbox = self.feed.outbox
        if outbox:
            kept = [spot for spot in outbox if selection.allows(spot.hz)]
            outbox.clear()
            outbox.extend(kept)

    def process(self, block: IQBlock) -> None:
        if self.band != block.band:
            self.band = block.band
            self.spectrum = Spectrum()
            self.ready = False
        self.rows = self.monitor.process(block)
        if self.spectrum.push(block.samples):
            self.ready = True

    async def receive(self) -> None:
        args = self.args
        if args.demo and (args.once or args.seconds):
            # Run the same signal chain without real-time sleeps for snapshots.
            for block in demo.generate(self.rate):
                self.process(block)
                if self.monitor.now >= 1000 * (args.seconds or 12):
                    return
        source = (demo.stream(self.rate) if args.demo else
                  tci.stream(args.url, args.rx, self.rate, self.feed.outbox, self.feed.sent_to_tci))
        async with aclosing(source):
            async for block in source:
                self.process(block)
                if args.seconds:
                    if self.monitor.now >= args.seconds * 1000:
                        return
                elif args.once and self.ready:
                    return
                # A busy socket can have many frames buffered. Yield to input and paint.
                await asyncio.sleep(0)
