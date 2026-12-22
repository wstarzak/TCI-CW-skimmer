"""Interpret completed contest words independently of the raw transcript."""

import re
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace

CALL = re.compile(r"(?:[A-Z]{1,2}|[0-9][A-Z])[0-9]{1,3}[A-Z]{1,4}(?:/[A-Z0-9]{1,4})?")
REPORT = re.compile(r"5(?:NN|99)")
EXCHANGE = re.compile(r"[0-9NTA]{1,5}")
SAME_CHANNEL_HZ = 90
REPEAT_MS = 120_000
SINGLE_CALL_FIT = 60


@dataclass(frozen=True)
class Spot:
    call: str
    hz: int
    heard_ms: int
    wpm: int
    cq: bool
    report: str
    repeats: int
    quality: int = 0

    @property
    def eligible(self) -> bool:
        return self.repeats >= 2 or (self.cq and self.quality >= SINGLE_CALL_FIT)


@dataclass
class CallContext:
    """Short-lived cues belong to one decoder, even when two stations alternate."""

    previous: str = ""
    last_ms: int = -1
    cq_until: int = -1
    spot: Spot | None = None


class ContestLog:
    def __init__(self, on_call: Callable[[Spot, bool], None] | None = None):
        self.on_call = on_call
        self.bandmap: dict[str, Spot] = {}
        self._heard: dict[str, deque[tuple[int, int]]] = {}

    def expire(self, now: int) -> None:
        for call, spot in list(self.bandmap.items()):
            if now - spot.heard_ms >= 600_000:
                del self.bandmap[call]
                self._heard.pop(call, None)

    def word(self, ctx: CallContext, hz: int, word: str, now: int, wpm: int, fit: int) -> None:
        """Consume exactly one newly finalized word, including buffered openings."""
        previous = ctx.previous if now - ctx.last_ms < 10_000 else ""
        ctx.previous, ctx.last_ms = word, now
        spot = ctx.spot
        if word == "CQ":
            ctx.cq_until = now + 15_000
            ctx.spot = None
            return
        if word == "TEST" and spot and previous == spot.call:
            # CALL TEST and TU CALL TEST can qualify a prior observation.
            # The suffix isn't another hearing and mustn't reset its age.
            if not spot.cq:
                ctx.spot = replace(spot, cq=True)
                self._update(ctx.spot)
                if self.on_call and not spot.eligible and ctx.spot.eligible:
                    self.on_call(ctx.spot, True)
            return
        if CALL.fullmatch(word):
            cq = now <= ctx.cq_until or bool(spot and spot.cq and previous == word == spot.call)
            ctx.cq_until = -1
            heard = self._heard.setdefault(word, deque())
            while heard and now - heard[0][0] > REPEAT_MS:
                heard.popleft()
            nearby = [ms for ms, freq in heard if abs(freq - hz) < SAME_CHANNEL_HZ]
            # Replaying the same IQ after reopening a decoder isn't confirmation.
            if any(abs(now - ms) < 250 for ms in nearby):
                return
            heard.append((now, hz))
            repeats = 1 + sum(0 <= now - ms <= REPEAT_MS for ms in nearby)
            ctx.spot = Spot(word, hz, now, wpm, cq, "", repeats, fit)
            self._update(ctx.spot)
            if self.on_call:
                self.on_call(ctx.spot, False)
            return
        if REPORT.fullmatch(word):
            ctx.cq_until = -1
            if spot and now - spot.heard_ms < 15_000:
                ctx.spot = replace(spot, report=word)
                self._update(ctx.spot)
        elif (spot and spot.report == previous and REPORT.fullmatch(previous)
              and EXCHANGE.fullmatch(word)):
            ctx.spot = replace(spot, report=f"{previous} {word}")
            self._update(ctx.spot)
        elif word == "TU":
            ctx.cq_until = -1

    def _update(self, spot: Spot) -> None:
        current = self.bandmap.get(spot.call)
        if current is None or spot.heard_ms >= current.heard_ms:
            self.bandmap[spot.call] = spot
