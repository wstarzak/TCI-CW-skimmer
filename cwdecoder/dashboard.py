"""Interactive terminal interface. The receiver keeps running under modal views."""

from rich.text import Text
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import DataTable, Input, OptionList, Static
from websockets.exceptions import WebSocketException

from .bands import FULL, PRESETS, DecodeRange
from .console import plot
from .cw import CWMonitor, Track
from .receiver import Receiver


def track_state(monitor: CWMonitor, track: Track) -> str:
    if not monitor.decode_range.allows(track.hz):
        return "OUT"
    return track.state(monitor.now) if monitor.visible(track.hz) else "AWAY"


class FilterDialog(ModalScreen[tuple[int, int] | None]):
    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, monitor: CWMonitor):
        super().__init__()
        self.settings = monitor.filters

    def compose(self) -> ComposeResult:
        with Vertical(id="filters"):
            yield Static("RECEPTION FILTERS", classes="title")
            yield Static("Minimum dB above local noise  (3-100)")
            yield Input(str(self.settings.min_db), type="integer", id="threshold")
            yield Static("Maximum Morse speed in WPM  (10-60)")
            yield Input(str(self.settings.max_wpm), type="integer", id="speed")
            yield Static("Tab  Next    Enter  Apply    Esc  Cancel", classes="hint")

    def on_mount(self) -> None:
        self.query_one("#threshold", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        try:
            db = int(self.query_one("#threshold", Input).value)
            wpm = int(self.query_one("#speed", Input).value)
        except ValueError:
            self.notify("Enter both values as whole numbers.", severity="warning")
            return
        if not (3 <= db <= 100 and 10 <= wpm <= 60):
            self.notify("Use 3-100 dB and 10-60 WPM.", severity="warning")
            return
        self.dismiss((db, wpm))

    def action_cancel(self) -> None:
        self.dismiss(None)


class RangeDialog(ModalScreen[DecodeRange | None]):
    BINDINGS = [("escape", "cancel", "Cancel")]
    choices = (FULL, *PRESETS.values())

    def __init__(self, selection: DecodeRange):
        super().__init__()
        self.selection = selection

    def compose(self) -> ComposeResult:
        with Vertical(id="range-dialog"):
            yield Static("DECODE RANGE  /  IARU Region 1", classes="title")
            yield OptionList("Full receiver span", "Auto CW     Follow receiver across bands",
                             *(p.menu_label() for p in self.choices[2:]), id="presets")
            yield Static("Custom range in Hz, including both endpoints")
            limits = self.selection.intervals
            low, high = limits[0] if len(limits) == 1 else ("", "")
            with Horizontal(id="bounds"):
                yield Input(str(low), placeholder="From Hz", type="integer", id="from-hz")
                yield Input(str(high), placeholder="To Hz", type="integer", id="to-hz")
            yield Static("Up/Down  Preset    Tab  Edit    Enter  Apply    Esc  Cancel", classes="hint")

    def on_mount(self) -> None:
        presets = self.query_one(OptionList)
        self.query_one("#from-hz", Input).border_title = "From (Hz)"
        self.query_one("#to-hz", Input).border_title = "To (Hz)"
        if self.selection in self.choices:
            presets.highlighted = self.choices.index(self.selection)
            presets.focus()
        else:
            self.query_one("#from-hz", Input).focus()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(self.choices[event.option_index])

    def on_input_submitted(self, event: Input.Submitted) -> None:
        try:
            low = int(self.query_one("#from-hz", Input).value)
            high = int(self.query_one("#to-hz", Input).value)
        except ValueError:
            self.notify("Enter both frequencies in whole Hz.", severity="warning")
            return
        try:
            self.dismiss(DecodeRange.custom(low, high))
        except ValueError as exc:
            self.notify(str(exc), severity="warning")

    def action_cancel(self) -> None:
        self.dismiss(None)


class FrequencyDialog(ModalScreen[int | None]):
    BINDINGS = [("escape", "cancel", "Cancel")]

    def compose(self) -> ComposeResult:
        with Vertical(id="new"):
            yield Static("Open a pinned decoder   /   Hz")
            yield Input(placeholder="7030000", type="integer")
            yield Static("Enter  Open     Esc  Cancel", classes="hint")

    def on_mount(self) -> None:
        self.query_one(Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        try:
            hz = int(event.value)
        except ValueError:
            hz = 0
        if hz <= 0:
            self.notify("Enter a positive frequency in Hz", severity="warning")
            return
        self.dismiss(hz)

    def action_cancel(self) -> None:
        self.dismiss(None)


class Inspector(ModalScreen):
    BINDINGS = [(key, "close", "Back") for key in ("escape", "d", "b", "q")]

    def __init__(self, monitor: CWMonitor, track_id: int | None):
        super().__init__()
        self.monitor = monitor
        self.track_id = track_id

    def compose(self) -> ComposeResult:
        with Vertical(id="inspect"):
            yield Static("BANDMAP  /  last 10 minutes" if self.track_id is None
                         else f"DECODER  /  {self.track_id:02d}", classes="title")
            with VerticalScroll():
                yield Static(id="content")
            yield Static("Esc  Back     Up / Down  Scroll", classes="hint")

    def on_mount(self) -> None:
        self.refresh_text()
        self.set_interval(0.25, self.refresh_text)

    def refresh_text(self) -> None:
        m = self.monitor
        view = Text()
        if self.track_id is None:
            view.append("Frequency Hz   Call          Age    WPM   Traffic\n", "bold cyan")
            for s in sorted(m.bandmap.values(), key=lambda s: s.hz):
                flags = "WORKED " if s.call in m.worked else ""
                flags += "CQ " if s.cq else ""
                view.append(f"{s.hz:12,}   {s.call:<11} {(m.now - s.heard_ms) // 1000:4}s"
                            f"    {s.wpm:3}   {flags}{s.report}\n")
            if not m.bandmap:
                view.append("Waiting for complete callsigns...", "dim")
        elif track := m.tracks.get(self.track_id):
            d = track.decoder
            view.append(f"{track.hz:,} Hz    {track_state(m, track)}    "
                        f"{'PINNED' if track.pinned else 'AUTO'}\n", "bold cyan")
            view.append(f"{d.wpm or '--'} WPM    {d.snr:+.0f} dB    Timing fit {d.quality}/100\n")
            dsp = track.dsp
            if dsp.bandwidth:
                mode = "Coherent" if dsp.locked else "Envelope"
                view.append(f"{mode}    Noise bandwidth {dsp.bandwidth:.0f} Hz    "
                            f"Word revisions {d.reader.revisions}\n", "dim")
            spacing = d.spacing
            if len(spacing.gaps) >= 2:
                view.append(f"Est. gaps (dots)    Letter {spacing.letter:.1f}    "
                            f"Word {spacing.word:.1f}    Split {spacing.boundary:.1f}\n", "dim")
            if track.spot:
                s = track.spot
                reason = "Eligible" if s.eligible else "Held for confirmation"
                view.append(f"{reason}  {s.call}   x{s.repeats}   {s.report}", "yellow")
            view.append("\n\nRaw transcript\n", "bold cyan")
            view.append(track.text or "Waiting for Morse...", "white")
        else:
            view.append("This decoder has expired.")
        content = self.query_one("#content", Static)
        if content.content != view:
            content.update(view)
            if self.track_id is not None:
                self.query_one(VerticalScroll).scroll_end(animate=False)

    def action_close(self) -> None:
        self.dismiss()


class Dashboard(App):
    CSS = """
    Screen { background: #0c1521; color: #dce7f1; }
    .title { background: #17364b; color: #84e6f4; text-style: bold; padding: 0 1; }
    #spectrum { margin: 0 1; height: auto; }
    #status { height: 3; color: #87bbcc; padding: 0 1; }
    DataTable { height: 1fr; background: #0c1521; }
    DataTable > .datatable--header { background: #182b3c; color: #abd5e4; text-style: bold; }
    DataTable > .datatable--cursor { background: #17637a; color: white; }
    .hint { background: #152638; color: #cbdaea; padding: 0 1; height: auto; }
    #shortcuts { padding: 0; }
    ModalScreen { align: center middle; background: #000000 60%; }
    #new, #inspect, #filters, #range-dialog { background: #122335; border: round #49c1d4; padding: 1 2; }
    #new { width: 44; height: auto; }
    #filters { width: 50; height: auto; }
    #range-dialog { width: 68; max-width: 100%; height: 23; max-height: 100%; }
    #presets { height: 1fr; }
    #bounds { height: 3; }
    #bounds Input { width: 1fr; }
    #inspect { width: 90%; height: 80%; }
    #content { padding: 1; }
    """
    BINDINGS = [
        ("a", "scan", "Scan"), ("n", "new", "New"), ("p", "pin", "Pin"),
        ("x", "close_track", "Close"), ("d", "detail", "Detail"),
        ("w", "worked", "Worked"), ("b", "bandmap", "Bandmap"),
        ("f", "filters", "Filters"), ("r", "range", "Range"),
        ("plus,equals", "threshold(1)", "Raise threshold"),
        ("minus", "threshold(-1)", "Lower threshold"),
        ("q", "quit", "Quit"),
    ]

    def __init__(self, receiver: Receiver):
        super().__init__()
        self.receiver = receiver
        self.monitor = receiver.monitor
        self.failure = None
        self.banner = Static("CW   /   Waiting for receiver IQ...", classes="title")
        self.graph = Static(id="spectrum")
        self.status = Static(id="status")
        self.table = DataTable(cursor_type="row", zebra_stripes=True, show_row_labels=False)
        self.ids: list[int] = []
        self.cache = {}
        self.table_width = 0

    def compose(self) -> ComposeResult:
        yield self.banner
        yield self.graph
        yield self.status
        yield self.table
        yield Static("N New  P Pin  X Close  A Scan  F Filter  R Range  D View  W Work  B Map  Q Quit",
                     id="shortcuts", classes="hint")

    def on_mount(self) -> None:
        self.table.focus()
        self.run_worker(self.listen())
        self.set_interval(0.125, self.paint)

    async def listen(self) -> None:
        try:
            await self.receiver.receive()
        except (OSError, ValueError, WebSocketException) as exc:
            self.failure = exc
            self.exit(return_code=1)

    def selected(self) -> Track | None:
        index = self.table.cursor_row
        if 0 <= index < len(self.ids):
            return self.monitor.tracks.get(self.ids[index])
        return None

    def paint(self) -> None:
        r, m = self.receiver, self.monitor
        if r.band is None:
            return
        pins = sum(t.pinned for t in m.tracks.values())
        mode = ("HYBRID" if pins else "AUTO") if m.auto else "MANUAL"
        self.banner.update(f"CW  /  {r.label}    {r.band.center_hz:,} Hz    "
                           f"{r.band.rate_hz / 1000:g} kHz    {mode}    "
                           f"{len(m.tracks)}/{m.limit} tracks    {pins} pinned")
        visible = [t for t in m.tracks.values() if m.visible(t.hz)]
        if r.ready:
            width = max(32, min(self.size.width - 8, r.spectrum.size))
            bars = max(3, min(10, self.size.height // 3 - 1))
            self.graph.update(plot(r.band, r.spectrum.read(width), [t.hz for t in visible],
                                   bars, m.decode_range))
            r.ready = False
        active = sum(t.state(m.now) == "LIVE" for t in visible)
        feed = r.feed
        tci = f"TCI sent {feed.tci_sent}" if feed.outbox is not None else "TCI off (--tci-spots)"
        self.status.update(f"Decode   {m.decode_range.status(r.band)}\n"
                           f"{active} live  {m.checking} checking  {len(m.bandmap)} calls  "
                           f"{len(m.worked)} worked  |  +/- {m.filters.min_db} dB  "
                           f"Max {m.filters.max_wpm} WPM\n"
                           f"Decoded {feed.decoded}   {tci}   Duplicates {feed.duplicates}   "
                           f"Held {feed.held}")
        self.fill_table()

    def fill_table(self) -> None:
        m = self.monitor
        selected = self.selected()
        ids = list(m.tracks)
        width = self.size.width
        text_width = max(16, width - 58)
        if width != self.table_width:
            self.table.clear(columns=True)
            self.table_width = width
            for key, label, size in [
                ("id", "ID", 5), ("hz", "Hz", 11), ("state", "State", 5),
                ("snr", "dB", 4), ("wpm", "WPM", 3), ("call", "Call", 11),
                ("text", "Decoded text", text_width),
            ]:
                self.table.add_column(label, key=key, width=size)
            self.cache.clear()
            self.ids = []
        for old in self.ids:
            if old not in m.tracks:
                self.table.remove_row(str(old))
                self.cache.pop(old, None)
        keys = ("id", "hz", "state", "snr", "wpm", "call", "text")
        for t in m.tracks.values():
            d = t.decoder
            state = track_state(m, t)
            call = t.spot.call if t.spot else ""
            if call in m.worked:
                call = "W " + call
            elif t.spot and t.spot.cq:
                call = "CQ " + call
            row = (f"{'*' if t.pinned else ' '}{t.id:02d}", f"{t.hz:,}", state,
                   f"{d.snr:+.0f}" if state == "LIVE" else "--", str(d.wpm or "--"),
                   call, t.text[-text_width:] or "--")
            if t.id not in self.cache:
                self.table.add_row(*row, key=str(t.id))
            elif self.cache[t.id] != row:
                for key, old, new in zip(keys, self.cache[t.id], row):
                    if old != new:
                        self.table.update_cell(str(t.id), key, new)
            self.cache[t.id] = row
        if ids != self.ids and selected is not None and selected.id in ids:
            self.table.move_cursor(row=ids.index(selected.id), animate=False)
        self.ids = ids

    def action_scan(self) -> None:
        self.monitor.toggle_scan()
        self.paint()

    def action_filters(self) -> None:
        self.push_screen(FilterDialog(self.monitor), self.apply_filters)

    def action_range(self) -> None:
        self.push_screen(RangeDialog(self.monitor.decode_range), self.apply_range)

    def apply_range(self, selection: DecodeRange | None) -> None:
        if selection is not None:
            self.receiver.set_range(selection)
            self.paint()

    def apply_filters(self, values: tuple[int, int] | None) -> None:
        if values is not None:
            self.monitor.set_filters(*values)
            self.paint()

    def action_threshold(self, delta: int) -> None:
        settings = self.monitor.filters
        db = max(3, min(100, settings.min_db + delta))
        self.apply_filters((db, settings.max_wpm))

    def action_new(self) -> None:
        self.push_screen(FrequencyDialog(), self.open_frequency)

    def open_frequency(self, hz: int | None) -> None:
        if hz is None:
            return
        try:
            track = self.monitor.open(hz)
        except ValueError as exc:
            self.notify(str(exc), severity="warning")
            return
        self.fill_table()
        self.table.move_cursor(row=self.ids.index(track.id), animate=False)
        if not self.monitor.decode_range.allows(hz):
            self.notify("Pin paused outside the decode range. Press R to change it.")
        elif not self.monitor.visible(hz):
            self.notify("Pinned outside the current receiver span.")

    def action_pin(self) -> None:
        if track := self.selected():
            track.pinned = not track.pinned
            self.paint()

    def action_close_track(self) -> None:
        if track := self.selected():
            self.monitor.close(track.id)
            self.fill_table()

    def action_worked(self) -> None:
        track = self.selected()
        if track and track.spot:
            self.monitor.worked.symmetric_difference_update({track.spot.call})
            self.paint()
        else:
            self.notify("Select a decoder with a callsign first.")

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        self.action_detail()

    def action_detail(self) -> None:
        if track := self.selected():
            self.push_screen(Inspector(self.monitor, track.id))

    def action_bandmap(self) -> None:
        self.push_screen(Inspector(self.monitor, None))
