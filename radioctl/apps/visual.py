"""Live radioctl dashboard over negotiated configuration and receive events."""

from collections import deque
from textwrap import wrap
import time

from radioctl import Completion, Metadata, Outcome, Packet
from radioctl.configuration import display_value
from radioctl.registry import describe, family_name

from .scan import Counters, Scanner
from .terminal import HISTORY, TerminalDashboard, clock


COUNTERS = (
    ("attempts", "Visits"), ("detected", "Hits"), ("preamble_irq", "Pre"), ("valid_header", "Hdr"),
    ("received", "RX"), ("bad_header", "Bad hdr"), ("bad_crc", "CRC"),
    ("timeouts", "T/O"), ("no_packet", "Empty"), ("usb_drops", "Drops"),
)


def describe_phy(radio, config):
    family = family_name(config.family)
    schema = radio.capabilities.families.get(config.family, {})
    fields = [(field, describe(0, config.family, field)) for field in schema.values() if field.id in config.fields]
    highlights = {"frequency", "bandwidth", "spreading-factor", "bit-rate"}
    primary = [(field, description) for field, description in fields if description.name in highlights]
    parts = [family]
    for field, description in primary or fields[:2]:
        value = field.logical(config.fields[field.id])
        if description.name == "spreading-factor":
            parts.append(f"SF{value}")
        elif description.name in highlights:
            parts.append(display_value(value, description.unit))
        else:
            parts.append(f"{field.key or description.name} {display_value(value, description.unit)}")
    return "  ".join(parts)


class RadioVisual(TerminalDashboard):
    def __init__(self, stream, radio, duration, *, log=None, raw=None):
        super().__init__(stream)
        self.radio = radio
        self.duration = duration
        self.log = log
        self.raw = raw
        self.title = "Starting"
        self.started = None
        self.sampled = None
        self.previous = {}
        self.history = {}
        self.stats = {}
        self.profiles = {}
        self.scanner = None
        self.activity = "received"
        self.unit = "pkt/s"
        self.packet = None
        self.completion = None

    def monitor(self, configuration):
        counters = Counters.for_radio(self.radio)
        self.stats = {None: counters}
        self.profiles = {None: describe_phy(self.radio, configuration)}
        self.start("Receiving")

    def scan(self, scanner):
        self.scanner = scanner
        self.stats = scanner.stats
        self.profiles = {visit.name: describe_phy(self.radio, visit.configuration) for visit in scanner.order}
        self.activity = "attempts"
        self.unit = "visits/s"
        self.start("Scanning")

    def start(self, title):
        self.title = title
        self.started = self.sampled = time.monotonic()
        self.previous = {name: stats.counts[self.activity] for name, stats in self.stats.items()}
        self.history = {name: deque(maxlen=HISTORY) for name in self.stats}
        self.refresh()

    def event(self, event, profile, classification, matching=True):
        if self.scanner is None:
            Scanner.record(self.stats[None], event)
        if isinstance(event, Packet) and matching:
            self.packet = event, profile, classification
        elif isinstance(event, Completion):
            self.completion = event, profile

    def tick(self):
        now = time.monotonic()
        if now - self.sampled < 1:
            return
        for name, stats in self.stats.items():
            value = stats.counts[self.activity]
            self.history[name].append((value - self.previous[name]) / (now - self.sampled))
            self.previous[name] = value
        self.sampled = now
        self.refresh()

    def __exit__(self, kind, error, trace):
        self.title = "Stopped" if kind is KeyboardInterrupt else "Ended with error" if kind else "Complete"
        super().__exit__(kind, error, trace)

    def packet_line(self):
        if self.packet is None:
            return "Last packet  Waiting for a packet"
        event, profile, classification = self.packet
        items = ["Last packet", f"{len(event.payload)} B", *(name for name in (profile, classification) if name)]
        rssi = event.metadata.get(Metadata.RSSI_HALF_DBM, event.metadata.get(Metadata.SIGNAL_RSSI_HALF_DBM))
        if rssi is not None:
            items.append(f"{rssi / 2:g} dBm")
        if Metadata.SNR_QUARTER_DB in event.metadata:
            items.append(f"SNR {event.metadata[Metadata.SNR_QUARTER_DB] / 4:+g} dB")
        return "  ".join(items)

    def screen(self, width, final=False):
        elapsed = time.monotonic() - self.started if self.started is not None else 0
        if self.duration is not None:
            elapsed = min(elapsed, self.duration)
        timer = f"{clock(elapsed)} / {clock(self.duration)}" if self.duration is not None else clock(elapsed)
        rows = [f"radioctl   {self.title}   {timer}",
                f"{self.radio.session.identity} / radio {self.radio.index} / {self.radio.capabilities.name}"]
        if self.duration is not None:
            rows.append(self.progress(elapsed, self.duration))
        if self.scanner is not None:
            rows.append("Order  " + " > ".join(visit.name for visit in self.scanner.order))
        tail = [self.packet_line()]
        if self.completion is not None:
            event, profile = self.completion
            outcome = Outcome._value2member_map_.get(event.outcome)
            timing = [f"{label} {event.metadata[tag] / 1000:g} ms"
                      for tag, label in ((Metadata.SWITCH_US, "switch"), (Metadata.CAD_US, "CAD"),
                                         (Metadata.RX_READY_US, "RX ready")) if tag in event.metadata]
            tail.append("  ".join(["Last result", *(item for item in (profile,) if item),
                                   outcome.name if outcome is not None else f"Outcome {event.outcome}", *timing]))
        if self.scanner is not None and self.scanner.cycle_us is not None:
            tail.append(f"Last scan cycle  {self.scanner.cycle_us / 1000:g} ms")
        if self.radio.session.discarded_frames:
            tail.append(f"Discarded transport frames  {self.radio.session.discarded_frames}")
        if final:
            tail.extend(f"{label}  {path}" for label, path in (("Log", self.log), ("Raw", self.raw)) if path)
        else:
            tail.append("Ctrl+C to stop")
        tail = [line for text in tail for line in wrap(text, width)]

        ceiling = max((max(series) for series in self.history.values() if series), default=0)
        height = self.size().lines if self.terminal and not final else None
        for index, (name, counters) in enumerate(self.stats.items()):
            rates = self.history[name]
            last = f"{rates[-1]:.1f}" if rates else "--"
            bars = self.sparkline(rates, ceiling).rjust(HISTORY)
            counts = "  ".join(f"{label} {counters.counts[key]}" for key, label in COUNTERS if key in counters.counts)
            block = [f"{name or 'Continuous RX'}  {self.profiles[name]}", f"  {bars}  {last} {self.unit}",
                     *wrap(counts, width, initial_indent="  ", subsequent_indent="  ")]
            if height is not None and index and len(rows) + len(block) + len(tail) + 2 >= height:
                rows.append(f"  {len(self.stats) - index} more profiles in the final summary")
                break
            rows.extend(block)
        return [*rows, "", *tail]
