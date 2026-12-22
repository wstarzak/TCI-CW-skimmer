"""Optional local outputs and per-session spotting counts."""

import asyncio
from collections import deque
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone

from .contest import SAME_CHANNEL_HZ, Spot

COOLDOWN_MS = 60_000


class SpotFeed:
    def __init__(self, to_tci: bool = False):
        self.outbox: deque[Spot] | None = deque() if to_tci else None
        self.clients: set[asyncio.StreamWriter] = set()
        self._recent: deque[Spot] = deque()
        self.decoded = 0
        self.held = 0
        self.duplicates = 0
        self.tci_sent = 0

    def sent_to_tci(self) -> None:
        self.tci_sent += 1

    @asynccontextmanager
    async def serve(self, port: int | None):
        if port is None:
            yield
            return
        server = await asyncio.start_server(self.client, "127.0.0.1", port)
        try:
            yield
        finally:
            server.close()
            for client in self.clients:
                client.close()
            await server.wait_closed()

    async def client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.clients.add(writer)
        try:
            writer.write(b"CWDecoder local spots\r\n")
            while await reader.read(1024):
                pass
        except ConnectionError:
            pass
        finally:
            self.clients.discard(writer)
            writer.close()
            with suppress(ConnectionError):
                await writer.wait_closed()

    def publish(self, spot: Spot, upgraded: bool = False) -> None:
        if upgraded:
            self.held -= 1  # TEST completed a previously unconfirmed CALL.
        else:
            self.decoded += 1
        if not spot.eligible:
            self.held += 1
            return
        while self._recent and spot.heard_ms - self._recent[0].heard_ms >= COOLDOWN_MS:
            self._recent.popleft()
        if any(s.call == spot.call and abs(s.hz - spot.hz) < SAME_CHANNEL_HZ
               and abs(spot.heard_ms - s.heard_ms) < COOLDOWN_MS for s in self._recent):
            self.duplicates += 1
            return
        self._recent.append(spot)
        if self.outbox is not None:
            self.outbox.append(spot)
        stamp = datetime.now(timezone.utc).strftime("%H%MZ")
        kind = "CQ" if spot.cq else "DE"
        line = (f"DX de CWLOCAL: {spot.hz / 1000:9.1f}  {spot.call:<12} "
                f"CW {spot.wpm} WPM {kind}             {stamp}\r\n")
        for client in self.clients:
            if client.transport.get_write_buffer_size() > 65536:
                client.close()
            elif not client.is_closing():
                client.write(line.encode("ascii"))
