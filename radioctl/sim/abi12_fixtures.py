"""ABI 1.2 conformance endpoints encoded independently of the host."""

from dataclasses import replace
from functools import cache
from struct import pack

from .conformance_fixtures import Parameter, Peer, RadioSpec, fixed_frequency, private, record


def frequency(family, position, values, default=None, *, physical=False, interval=False, step=0):
    data = pack("<BBBBBQ", physical, family, position, 0 if interval else len(values), default is not None, step)
    data += b"".join(pack("<Q", value) for value in values)
    if default is not None:
        data += pack("<Q", default)
    return record(17, data)


def plan(family, selector, name, channels):
    label = name.encode()
    return record(19, pack("<BIB", family, selector, len(label)) + label + bytes((len(channels),))
                  + b"".join(pack("<IQ", channel, hz) for channel, hz in channels))


def rule(family, operation, field, guards, permitted, *, interval=False):
    data = bytes((family, operation, field, len(guards), 0 if interval else 1, 1 if interval else len(permitted)))
    data += b"".join(pack("<BBI", 1, key, value) for key, value in guards)
    return record(18, data + b"".join(pack("<I", value & 0xffffffff) for value in permitted))


def packet_format(family, operation, selector, maximum, name):
    label = name.encode()
    return record(20, pack("<BBBIHHHBBB", family, operation, 25, selector, maximum - 5,
                           maximum, maximum + 2, 2 if operation == 6 else 0, 2 if operation == 4 else 0,
                           len(label)) + label)


@cache
def models12():
    tx = RadioSpec("TX only", {2: (fixed_frequency(),)}, max_rx=0, max_tx=128, cancelable=False)
    rx = RadioSpec("Fixed receiver", {2: (fixed_frequency(),)}, configurable=False)

    five, nine = 6489600000, 7987200000
    uwb = RadioSpec("Wide UWB", {32: (Parameter(23, (5, 9), 5), Parameter(1, (five, nine), five, width=8))})
    uwb = replace(uwb, rule=lambda _, f: {5: five, 9: nine}[f[23]] == f[1])
    wide = (frequency(32, 1, (five, nine), five) + frequency(32, 0, (6000000000, 8500000000),
                                                             physical=True, interval=True)
            + plan(32, 0, "uwb_channels", ((5, five), (9, nine))))
    dual = RadioSpec("Dual representation", {2: (Parameter(1, (868100000, five), 868100000, width=8),)})
    legacy = replace(dual, families={2: (Parameter(1, (868100000,), 868100000),)})
    legacy0 = replace(legacy, readback="none", families={2: (Parameter(1, (868100000,), None),)})
    # A 1.2 mirror and the legacy personality expose only the exact u32 projection.
    mirror = record(2, b"\x02\x01\x01" + pack("<I", 868100000))
    mirror += record(10, pack("<BBBBBBII", 0, 2, 1, 0, 1, 255, 0, 868100000))
    dual_records = frequency(2, 0, (868100000, five), 868100000)

    plan_a = ((1, 868100000), (3, 868300000), (5, 868500000), (7, 868700000))
    plan_b = ((2, 869100000), (6, 869500000))
    radio_channels = {1: dict(plan_a), 2: dict(plan_b)}
    regions = RadioSpec("Channel plan radio", {1: (
        Parameter(23, (1, 2, 3, 5, 6, 7), 1), Parameter(24, (1, 2), 1),
        Parameter(2, (125000, 250000), 125000), Parameter(22, (0xfffffff6, 0xfffffffd, 0), 0, signed=True),
        private(128, "mode-a", (0, 1), 0, "Select processing mode A"),
        private(129, "mode-b", (0, 1), 0, "Select processing mode B"),
    )}, max_tx=128, rule=lambda _, f: f[23] in radio_channels[f[24]] and not (f[128] and f[129]),
        tx_policy=lambda _, f: not (f[23] == 7 and f[22] == 0) and (f[2] != 250000 or f[22] == 0xfffffff6))
    regions_records = (plan(1, 1, "manufacturer_plan_a", plan_a) + plan(1, 2, "manufacturer_plan_b", plan_b)
                       + rule(1, 0, 129, ((128, 1),), (0,))
                       + rule(1, 6, 22, ((23, 7),), (-10, -3), interval=True)
                       + rule(1, 6, 22, ((2, 250000),), (-10,))
                       + record(15, b"\x01\x17\x00" + pack("<II", 0, 15)))

    formats = RadioSpec("Directional packet formats", {2: (Parameter(25, (1, 2), 1),)},
                        max_rx=2047, max_tx=2047, format_selector=25, format_limits={1: 127, 2: 2047})
    framing = b"".join(packet_format(2, op, selector, length, name) for op in (4, 6)
                       for selector, length, name in ((1, 127, "short_frame"), (2, 2047, "long_frame")))
    commit = replace(tx, name="Committed TX settings", readback="committed")
    pending = replace(tx, name="TX settings activate during TX", readback="committed")

    return {"abi12-tx": ((tx,), (b"",), None, (), False),
            "abi12-mixed": ((replace(rx, group=1), replace(tx, group=1)), (b"", b""), None, (), False),
            "abi12-fixed": ((rx,), (b"",), None, (), False),
            "abi12-uwb": ((uwb,), (wide,), None, (), False),
            "abi12-dual-v0": ((dual,), (dual_records + mirror,), 0, (legacy0,), True),
            "abi12-dual-v1": ((dual,), (dual_records + mirror,), 1, (legacy,), True),
            "abi12-plans": ((regions,), (regions_records,), None, (), False),
            "abi12-formats": ((formats,), (framing,), None, (), False),
            "abi12-commit-only": ((commit,), (record(21, b"\x01"),), None, (), False),
            "abi12-pending": ((pending,), (record(21, b"\x03"),), None, (), False)}


class Peer12(Peer):
    def __init__(self, model):
        radios, extra, self.legacy_minor, self.legacy, mirror = models12()[model]
        super().__init__(model, radios)
        self.modern = radios
        self.modern_descriptors = []
        for radio, addition, base in zip(radios, extra, self.descriptors):
            if mirror:
                # Replace the empty family record with its u32 mirror from the raw fixture.
                empty = record(2, bytes((next(iter(radio.families)),)))
                base = base.replace(empty, b"", 1)
            self.modern_descriptors.append(base + addition)
        self.mode = None

    def receive(self, raw):
        if len(raw) < 4:
            return []
        if raw[0] == 0 and raw[1] and raw[2:4] == b"\x01\xff":
            self.requests.append(raw)
            response = bytes((1, raw[1], 1, 255))
            if self.receiving or self.scheduled:
                return [response + b"\x03"]
            configured = any(self.radios[index].configurable for index in self.committed)
            if raw[4:] == b"\x01\x02":
                if self.mode not in (None, 2) and configured:
                    return [response + b"\x03"]
                self.mode, self.radios, self.descriptors = 2, self.modern, self.modern_descriptors
            elif raw[4:] == b"\x01" and self.legacy_minor is not None:
                if self.mode == 2 and configured:
                    return [response + b"\x03"]
                self.mode, self.radios = self.legacy_minor, self.legacy
                self.descriptors = [radio.descriptor() for radio in self.legacy]
                self.descriptors[0] += record(16, b"\x02")
            else:
                detail = record(126, b"\x02") if raw[4:] == b"\x01" else b""
                return [response + b"\x02" + detail]
            return [response + bytes((0, 1, self.mode, len(self.radios), 0, 2)) + self.identity]
        if self.mode is None:
            return [bytes((1, raw[1], raw[2], raw[3], 8))]
        return super().receive(raw)
