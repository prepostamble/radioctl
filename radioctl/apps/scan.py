"""Host-owned scheduling and aggregation of bounded acquisitions."""

from collections import Counter
from dataclasses import dataclass, field
import time

from radioctl import Completion, Configuration, Metadata, Observation, ObservationEvent, Op, Outcome, Packet, Rejected, State

OBSERVATION_COUNTS = (
    (Observation.ACTIVITY, "detected"), (Observation.PREAMBLE, "preamble_irq"),
    (Observation.HEADER, "valid_header"), (Observation.BAD_HEADER, "bad_header"),
    (Observation.BAD_CRC, "bad_crc"), (Observation.RADIO_TIMEOUT, "timeouts"),
)


@dataclass(frozen=True)
class Visit:
    name: str
    configuration: Configuration
    arguments: dict
    dwell_ms: int = 0


@dataclass
class Counters:
    outcomes: Counter = field(default_factory=Counter)
    counts: Counter = field(default_factory=Counter)
    metrics: dict = field(default_factory=dict)
    occupied_us: int | None = None
    last_frame_attempt: int | None = None

    @classmethod
    def for_radio(cls, radio, scanning=False):
        counts = Counter({label: 0 for flag, label in OBSERVATION_COUNTS
                          if radio.capabilities.observations & flag})
        counts["received"] = 0
        if scanning:
            counts["attempts"] = counts["no_packet"] = counts["usb_drops"] = 0
        return cls(counts=counts)


class Scanner:
    def __init__(self, radio, order, *, adaptive=False, retries=0):
        self.radio = radio
        self.order = tuple(order)
        if not self.order or any(visit.dwell_ms < 0 for visit in self.order):
            raise ValueError("A scan needs a non-empty order and nonnegative dwell")
        self.adaptive = adaptive
        if retries < 0:
            raise ValueError("Retry count must be nonnegative")
        self.retries = retries
        self.stats = {visit.name: Counters.for_radio(radio, scanning=True) for visit in self.order}
        self.starts = {}
        self.cycle_us = None

    def run(self, seconds, on_event=lambda visit, event: None, on_tick=lambda scanner: None,
            clock=time.monotonic):
        session = self.radio.session
        deadline = float("inf") if seconds is None else clock() + seconds
        token = None
        previous_cycle = clock()
        try:
            while clock() < deadline:
                for visit in self.order:
                    dwell_until = clock() + visit.dwell_ms / 1000
                    retries_left = self.retries
                    counters = self.stats[visit.name]
                    extra = (self.adaptive and counters.last_frame_attempt is not None
                             and counters.counts["attempts"] - counters.last_frame_attempt < 16)
                    while clock() < deadline:
                        started = clock()
                        token = self.radio.acquire(visit.configuration, visit.arguments)
                        counters.counts["attempts"] += 1
                        if visit.name in self.starts:
                            counters.metrics["gap_us"] = round((started - self.starts[visit.name]) * 1e6)
                        self.starts[visit.name] = started

                        result = None
                        while clock() < deadline and result is None:
                            event = session.next_event(min(0.2, max(0, deadline - clock())))
                            if event is not None and event.radio == self.radio.index and event.token == token:
                                self.record(counters, event)
                                on_event(visit, event)
                                if isinstance(event, Completion):
                                    result = event.outcome
                                    token = None
                            on_tick(self)
                        if result in (Outcome.FAULT, Outcome.DISABLED):
                            if retries_left and self.wait_for_idle(deadline, clock):
                                retries_left -= 1
                                continue
                            raise OSError(f"Acquisition ended with {Outcome(result).name}; inspect radioctl status")
                        if result != Outcome.QUIET:
                            break
                        if clock() >= dwell_until:
                            if not extra:
                                break
                            extra = False
                now = clock()
                self.cycle_us = round((now - previous_cycle) * 1e6)
                previous_cycle = now
        finally:
            if token is not None and not session.failed and Op.CANCEL in self.radio.capabilities.operations:
                try:
                    self.radio.cancel(token)
                except Rejected:
                    # A terminal event may have reached the device before cancellation.
                    pass

    def wait_for_idle(self, deadline, clock):
        while (remaining := deadline - clock()) > 0:
            if self.radio.status().state == State.IDLE:
                return True
            self.radio.session.next_event(min(remaining, 0.2))
        return False

    @staticmethod
    def record(counters, event):
        if isinstance(event, ObservationEvent):
            for flag, label in OBSERVATION_COUNTS:
                if event.flags & flag:
                    counters.counts[label] += 1
        elif isinstance(event, Packet):
            counters.counts["received"] += 1
        elif isinstance(event, Completion):
            counters.outcomes[event.outcome] += 1
            if event.outcome == Outcome.FRAME:
                counters.last_frame_attempt = counters.counts["attempts"]
            if event.outcome in (Outcome.ACQUISITION_EXPIRED, Outcome.BAD_HEADER, Outcome.BAD_CRC,
                                 Outcome.RADIO_TIMEOUT):
                counters.counts["no_packet"] += 1
            if event.outcome == Outcome.DROPPED:
                counters.counts["usb_drops"] += 1
            for field, label in ((Metadata.SWITCH_US, "switch_us"), (Metadata.CAD_US, "cad_us"),
                                 (Metadata.RX_READY_US, "rx_ready_us")):
                value = event.metadata.get(field)
                if value is not None:
                    counters.metrics[label] = value
                else:
                    counters.metrics.pop(label, None)
            if Metadata.OCCUPIED_US in event.metadata:
                counters.occupied_us = (counters.occupied_us or 0) + event.metadata[Metadata.OCCUPIED_US]
