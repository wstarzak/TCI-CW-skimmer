"""Manage independent decoder lifetimes on a single shared IQ stream."""

from collections.abc import Callable
from dataclasses import dataclass, field

from .bands import FULL, DecodeRange
from .channelizer import BATCH_MS, Batch, Channelizer
from .contest import CallContext, ContestLog, SAME_CHANNEL_HZ, Spot
from .dsp import Demodulator
from .model import Band, IQBlock
from .morse import CWDecoder, Filters

VALIDATE_MS = 2000
CANDIDATE_TIMEOUT_MS = 4000


@dataclass
class Track:
    id: int
    frequency: float
    pinned: bool
    last_ms: int
    decoder: CWDecoder
    opened_ms: int
    context: CallContext = field(default_factory=CallContext)
    heard: bool = False
    archive: str = ""
    dsp: Demodulator = field(default_factory=Demodulator)

    @property
    def hz(self) -> int:
        return round(self.frequency)

    @property
    def spot(self) -> Spot | None:
        return self.context.spot

    @property
    def text(self) -> str:
        return (self.archive + self.decoder.text)[-2048:].rstrip()

    def state(self, now: int) -> str:
        if self.decoder.too_fast:
            return "FAST"
        if not self.heard:
            return "WAIT"
        return "IDLE" if now - self.last_ms > 1000 else "LIVE"


class CWMonitor:
    def __init__(self, markers: set[int], *, auto=True, limit=50, idle=30, min_db=12, max_wpm=40,
                 on_call: Callable[[Spot, bool], None] | None = None, decode_range: DecodeRange = FULL):
        self.auto = auto
        self.decode_range = decode_range
        self.limit = limit
        self.idle_ms = idle * 1000
        self.filters = Filters(min_db, max_wpm)
        self.now = 0
        self.tracks: dict[int, Track] = {}
        self._pending: list[Track] = []
        self.contest = ContestLog(on_call)
        self.bandmap = self.contest.bandmap
        self.worked: set[str] = set()
        self._muted: set[int] = set()
        self._retry_after: dict[int, int] = {}
        self._next_id = 1
        self.bank: Channelizer | None = None
        for hz in sorted(markers):
            self.open(hz)

    def set_range(self, selection: DecodeRange) -> None:
        if selection == self.decode_range:
            return
        self.decode_range = selection
        self._pending = [t for t in self._pending if selection.allows(t.hz)]
        for track in list(self.tracks.values()):
            if not selection.allows(track.hz):
                self._exclude(track)
            elif track.spot and not selection.allows(track.spot.hz):
                track.context = CallContext()

    def _exclude(self, track: Track) -> None:
        if track.pinned:
            self._reset_signal(track)
        else:
            del self.tracks[track.id]

    def set_filters(self, min_db: int, max_wpm: int) -> None:
        raised = min_db > self.filters.min_db
        if max_wpm > self.filters.max_wpm:
            self._retry_after.clear()
        self.filters.min_db = min_db
        self.filters.max_wpm = max_wpm
        if raised:
            self._pending = [t for t in self._pending if not t.decoder.below_threshold]
        for track in list(self.tracks.values()):
            if self._reject_fast(track):
                continue
            if raised and not track.pinned and track.decoder.below_threshold:
                del self.tracks[track.id]

    @property
    def checking(self) -> int:
        return len(self._pending)

    def _reject(self, track: Track) -> None:
        track.context = CallContext()
        if track.pinned:
            return
        self._retry_after[track.hz] = self.now + 3000
        if track.id:
            del self.tracks[track.id]
        else:
            self._pending.remove(track)

    def _reject_fast(self, track: Track) -> bool:
        if not track.decoder.too_fast:
            return False
        self._reject(track)
        return True

    def visible(self, hz: int) -> bool:
        return (self.bank is not None and self.bank.band.low_hz <= hz < self.bank.band.high_hz
                and self.decode_range.allows(hz))

    def open(self, hz: int, pinned=True) -> Track:
        """Pin a known frequency or start a decoder and replay recent envelopes."""
        for track in self.tracks.values():
            if track.hz == hz or (self.decode_range.allows(hz) and not track.pinned
                                  and abs(track.hz - hz) <= 30):
                track.pinned |= pinned
                return track
        if len(self.tracks) >= self.limit:
            if not pinned or all(t.pinned for t in self.tracks.values()):
                raise ValueError("Decoder limit reached. Close a decoder first.")
            oldest = min((t for t in self.tracks.values() if not t.pinned),
                         key=lambda t: t.last_ms)
            del self.tracks[oldest.id]
        for track in self._pending:
            if self.decode_range.allows(hz) and abs(track.hz - hz) <= 30:
                self._pending.remove(track)
                track.pinned = pinned
                return self._promote(track)
        return self._promote(self._start(hz, pinned))

    def _start(self, hz: int, pinned: bool) -> Track:
        history = self.bank.history if self.visible(hz) else ()
        peak = 0.0
        if history:
            # Start replay at the acquired carrier's level. Otherwise a key
            # click before its first mark can look like a fast isolated dot.
            i = self.bank.index(hz)
            peak = max(float(abs(b.bins[:, i]).max()) for b in history)
        # ID zero stays private. Replay must not publish tentative callsigns.
        track = Track(0, hz, pinned, self.now, CWDecoder(peak, self.filters), self.now)
        for batch in history:
            self._feed(track, batch)
            if not self.visible(track.hz):
                self._reset_signal(track)
                break
        return track

    def _promote(self, track: Track) -> Track:
        track.id = self._next_id
        self._next_id += 1
        self.tracks[track.id] = track
        if len(self.tracks) >= self.limit:
            self._pending.clear()
        self._update_spot(track)
        return track

    def close(self, track_id: int) -> None:
        track = self.tracks.pop(track_id)
        # Prevent immediate automatic reacquisition until scanning is restarted.
        self._muted.add(track.hz)

    def toggle_scan(self) -> None:
        self.auto = not self.auto
        self._muted.clear()
        self._pending.clear()

    def _retune(self, band: Band) -> None:
        self.bank = Channelizer(band)
        self._pending.clear()
        self._retry_after.clear()
        for track in list(self.tracks.values()):
            if not self.visible(track.hz) and not track.pinned:
                del self.tracks[track.id]
                continue
            self._reset_signal(track)

    def _reset_signal(self, track: Track) -> None:
        # A gap in sample time must never be treated as part of a character.
        if track.decoder.text:
            track.archive = track.text + " / "
        track.decoder = CWDecoder(filters=self.filters)
        track.dsp = Demodulator()
        track.heard = False
        track.context = CallContext()
        track.last_ms = self.now

    def _feed(self, track: Track, batch: Batch) -> None:
        decoder = track.decoder
        levels, noise = track.dsp.process(self.bank, batch, track.frequency, decoder.filter_wpm)
        if decoder.feed(levels, noise):
            track.last_ms = self.now
            track.heard = True
            corrected = track.frequency + track.dsp.correction
            if self.bank.band.low_hz <= round(corrected) < self.bank.band.high_hz:
                track.frequency = corrected
                if not self.decode_range.allows(track.hz):
                    return
        if track.id and decoder.finished_words:
            self._update_spot(track)

    def _update_spot(self, track: Track) -> None:
        d = track.decoder
        if not self.decode_range.allows(track.hz) or d.too_fast or d.interference():
            d.finished_words.clear()
            track.context = CallContext()
            return
        for word, when, wpm, fit in d.take_words(self.now):
            self.contest.word(track.context, track.hz, word, when, wpm, fit)

    def _validate_pending(self, batch: Batch) -> None:
        for track in self._pending.copy():
            self._feed(track, batch)
            d = track.decoder
            if not self.visible(track.hz):
                self._pending.remove(track)
            elif d.too_fast or d.interference():
                self._reject(track)
            elif d.observed_ms >= VALIDATE_MS and d.plausible():
                self._pending.remove(track)
                self._promote(track)
                if not self._pending:
                    break
            elif self.now - track.opened_ms >= CANDIDATE_TIMEOUT_MS:
                self._reject(track)

    def _scan(self) -> None:
        if not self.decode_range.overlap(self.bank.band):
            return
        visible = [t for t in self.tracks.values() if self.visible(t.hz)] + self._pending
        if not self.auto and not visible:
            return
        self._retry_after = {hz: until for hz, until in self._retry_after.items() if until > self.now}
        for frequency, keyed in self.bank.peaks(self.filters.min_db, self.decode_range):
            if not self.visible(round(frequency)):
                continue
            closest = min(visible, key=lambda t: abs(t.frequency - frequency),
                          default=None)
            if closest and abs(closest.frequency - frequency) < SAME_CHANNEL_HZ:
                # Small frequency corrections keep the same decoder and timing.
                if abs(closest.frequency - frequency) < 40:
                    closest.frequency += (0.08 if closest.dsp.locked else 0.35) * (frequency - closest.frequency)
                continue
            # Keep probes bounded, with room for a weaker station to qualify
            # even if a strong interferer is first in the scan.
            if (self.auto and keyed and len(self.tracks) < self.limit
                    and len(self._pending) < self.limit + max(3, self.limit // 4)
                    and all(abs(frequency - hz) >= SAME_CHANNEL_HZ for hz in self._muted)
                    and all(abs(frequency - hz) >= SAME_CHANNEL_HZ for hz in self._retry_after)):
                track = self._start(round(frequency), pinned=False)
                if not self.visible(track.hz):
                    continue
                self._pending.append(track)
                visible.append(track)

    def process(self, block: IQBlock) -> dict[int, str]:
        if self.bank is None or block.band != self.bank.band:
            self._retune(block.band)
        for batch in self.bank.push(block.samples):
            self.now += BATCH_MS
            for track in list(self.tracks.values()):
                if self.visible(track.hz):
                    self._feed(track, batch)
                    if not self.visible(track.hz):
                        self._exclude(track)
                        continue
                    if self._reject_fast(track):
                        continue
                    if not track.pinned and track.decoder.interference():
                        self._reject(track)
                        continue
                if not track.pinned and self.now - track.last_ms > self.idle_ms:
                    del self.tracks[track.id]
            self._validate_pending(batch)
            if self.now % (2 * BATCH_MS) == 0:
                self._scan()
                self.contest.expire(self.now)
        return {t.hz: t.text for t in self.tracks.values() if self.visible(t.hz)}
