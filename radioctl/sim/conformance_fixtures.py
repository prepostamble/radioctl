"""Independent, deterministic ABI 1.1 peers for conformance testing."""

from dataclasses import dataclass, field, replace
from collections.abc import Callable
from functools import cache
from struct import pack, iter_unpack
from uuid import UUID

# This peer follows docs/radioctl-abi.md directly. It deliberately uses raw
# integers and struct rather than importing the host's serializers or registry.
NAMESPACE = UUID("29776abb-fdd3-47e9-9657-74c4c3ee736a").bytes


def record(tag, value):
    return bytes((tag, len(value))) + value


def words(*values):
    return pack("<" + "I" * len(values), *values)


def ieee_fcs(payload):
    crc = 0
    for byte in payload:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x8408 if crc & 1 else 0)
    return pack("<H", crc)


@dataclass(frozen=True)
class Parameter:
    key: int
    values: tuple
    default: int | None
    name: str = ""
    purpose: str = ""
    unit: int = 255
    interval: bool = False
    readonly: bool = False
    requires: tuple | None = None
    signed: bool = False
    step: int = 0
    width: int = 4

    def declaration(self):
        return bytes((self.key, 0 if self.interval else len(self.values))) + words(*self.values)

    def annotation(self, scope, owner):
        flags = ((1 if self.default is not None else 0) | (2 if self.readonly else 0)
                 | (4 if self.requires else 0) | (16 if self.name else 0))
        if not (flags or self.signed or self.unit != 255 or self.step):
            return b""
        value = pack("<BBBBBBI", scope, owner, self.key, self.signed, flags, self.unit, self.step)
        if self.default is not None:
            value += words(self.default)
        if self.requires:
            parent, required = self.requires
            value += bytes((parent,)) + words(required)
        if self.name:
            key = self.name.encode("ascii")
            value += NAMESPACE + bytes((len(key),)) + key + self.purpose.encode()
        return record(10, value)

    def accepts(self, value, settings):
        in_range = self.values[0] <= value <= self.values[-1] if self.interval else value in self.values
        active = self.requires is None or settings.get(self.requires[0]) == self.requires[1]
        return (in_range and (not self.step or (value - self.values[0]) % self.step == 0)
                and (value == self.default or (active and not self.readonly)))


@dataclass(frozen=True)
class RadioSpec:
    name: str
    families: dict
    max_rx: int = 127
    max_tx: int = 0
    metadata: tuple = (5,)
    payloads: tuple = (b"fixture packet",)
    samples: tuple = (b"",)
    extensions: dict = field(default_factory=dict)
    readback: str = "effective"
    group: int = 0
    concurrent_tx: bool = False
    rule: Callable[[int, dict[int, int]], bool] | None = None
    dynamic: Callable[[dict[int, int], bool], bool] | None = None
    format_limits: dict = field(default_factory=dict)
    observations: int = 0
    tx_fixed: bytes = b""
    ack_parameter: int | None = None
    hardware_fcs: bool = False
    schedule: str = ""
    configurable: bool = True
    format_selector: int = 128
    tx_policy: Callable[[int, dict[int, int]], bool] | None = None
    cancelable: bool = True

    def operations(self):
        ops = {3: ()} if self.configurable else {}
        if self.cancelable:
            ops[7] = ()
        ops[8] = ()
        if self.max_rx:
            ops[4] = ()
        if self.max_tx:
            ops[6] = ()
        if self.readback != "none":
            ops[10] = ()
        ops.update(self.extensions)
        return ops

    def descriptor(self):
        data = record(1, pack("<HH", self.max_rx, self.max_tx) + self.name.encode())
        for tag, groups in ((2, self.families), (3, self.operations())):
            for owner, params in groups.items():
                inline = tuple(p for p in params if p.width == 4)
                data += record(tag, bytes((owner,)) + b"".join(p.declaration() for p in inline))
                data += b"".join(p.annotation(tag - 2, owner) for p in inline)
        data += record(4, bytes(self.metadata))
        if self.tx_fixed:
            data += record(5, self.tx_fixed)
        if self.observations:
            data += record(7, pack("<H", self.observations))
        if self.group:
            data += record(11, bytes((self.group,)))
        if self.extensions:
            aliases = b"".join(pack("<BH", code, code - 127) for code in self.extensions)
            data += record(13, NAMESPACE + b"\0\0" + aliases)
        return data


def private(key, name, values, default, purpose, **kwargs):
    return Parameter(key, tuple(values), default, name, purpose, **kwargs)


def channel(values, default):
    return private(128, "channel", values, default, "Hardware channel index")


def fixed_frequency(frequency=433920000):
    return Parameter(1, (frequency,), frequency, readonly=True)


def fixed_configuration(spec, family):
    return bytes((family,)) + b"".join(p.default.to_bytes(p.width, "little") for p in spec.families[family])


def settings_from(params, body):
    settings = {}
    offset = 1
    for param in params:
        settings[param.key] = int.from_bytes(body[offset:offset + param.width], "little")
        offset += param.width
    return settings


@cache
def fixtures():
    manchester, three_of_six = 1, 2
    wmbus = RadioSpec("Wireless M-Bus S/T", {2: (
        Parameter(1, (868300000, 868950000), 868300000),
        private(128, "preset", (1, 2), 1, "S or T meter-to-other PHY preset"),
        private(129, "line-code", (manchester, three_of_six), manchester, "1 Manchester, 2 three-of-six"),
        private(130, "chip-rate", (32768, 100000), 32768, "Binary RF chips per second"),
        private(131, "decoded-bit-rate-num", (16384, 200000), 16384, "Decoded bit rate numerator in bit/s"),
        private(132, "decoded-bit-rate-den", (1, 3), 1, "Decoded bit rate denominator"),
        private(133, "framing", (1, 2), 1, "Synthetic S and T framing selections"),
        private(134, "symbol-rate", (32768, 100000), 32768, "Binary FSK waveform symbols per second"),
    )}, max_tx=100, rule=lambda phy, f: tuple(f.values()) in (
        (868300000, 1, 1, 32768, 16384, 1, 1, 32768), (868950000, 2, 2, 100000, 200000, 3, 2, 100000)))
    wmbus = replace(wmbus, tx_fixed=fixed_configuration(wmbus, 2))

    mac_frame = bytes.fromhex("41880134127856") + b"test"
    oqpsk = RadioSpec("802.15.4 O-QPSK DSSS", {30: (
        channel(range(11, 27), 11),
        private(129, "auto-ack", (0, 1), 0, "Enable simulated hardware acknowledgement handling"),
        private(130, "chips-per-symbol", (32,), 32, "DSSS spreading factor", readonly=True),
    )}, max_rx=125, max_tx=125, metadata=(5, 6, 128),
        payloads=(mac_frame + ieee_fcs(mac_frame),), extensions={128: ()}, ack_parameter=129, hardware_fcs=True)

    sun = RadioSpec("802.15.4 SUN FSK/OFDM", {
        2: (Parameter(20, (50000, 100000, 150000), 50000),
            private(128, "fec", (0, 1, 2), 0, "Fixture off, NRNSC, RSC FEC modes"),
            private(129, "rsc-interleave", (0, 1), 0, "Enable RSC interleaver", requires=(128, 2))),
        31: (private(128, "ofdm-option", (1, 2, 3, 4), 2, "SUN OFDM option"),
             private(129, "mcs", (0, 1, 2, 3, 4, 5, 6), None, "SUN OFDM modulation and coding scheme")),
    }, max_rx=2047, max_tx=2047, metadata=(5, 128),
        payloads=tuple(bytes(i % 256 for i in range(n)) for n in (256, 2046, 2047)),
        samples=tuple(record(128, NAMESPACE + bytes((3, mode))) for mode in (3, 4, 5)))

    ble = RadioSpec("Bluetooth LE Coded", {2: (
        channel(range(40), 37),
        private(129, "coding-s", (2, 8), 8, "LE Coded symbols per information bit"),
        private(130, "hardware-whitening", (1,), 1, "Whitening handled inside the controller", readonly=True),
        private(131, "crc-bits", (24,), 24, "CRC generated and checked inside the controller", readonly=True),
    )}, metadata=(5, 6, 128), samples=(record(6, b"\x01") + record(128, NAMESPACE + b"\x01\x25"),),
        extensions={128: (private(128, "window", (1, 20000), 1500, "Autonomous observation budget",
                                  interval=True, unit=6),)}, schedule="relative")

    zwave = RadioSpec("G.9959 regional presets", {2: (
        channel((0, 1, 2), 0),
        Parameter(20, (9600, 40000, 100000), 40000),
        private(129, "region", (1, 2), 1, "Synthetic regional channel table selector"),
        private(130, "line-code", (1, 2), 2, "1 Manchester, 2 NRZ"),
    )}, rule=lambda phy, f: (f[129], f[128], f[20], f[130]) in (
        (1, 0, 40000, 2), (1, 1, 9600, 1), (1, 2, 100000, 2),
        (2, 0, 100000, 2), (2, 1, 40000, 2)))

    def timestamp(tick, counter, secondary):
        return record(1, words(tick)) + record(128, NAMESPACE + b"\x01" + counter.to_bytes(5, "little")
                                               + b"\x02" + words(secondary))

    uwb = RadioSpec("802.15.4z HRP UWB", {32: (
        channel((5, 9), 5),
        private(129, "center-khz", (6489600, 7987200), 6489600, "RF centre in whole kHz"),
        private(130, "bandwidth-hz", (499200000,), 499200000, "Nominal channel bandwidth", readonly=True, unit=1),
    )}, metadata=(1, 5, 128), payloads=(b"ranging frame A", b"ranging frame B"),
        samples=(timestamp(0xfffffffe, (1 << 40) - 2, 400), timestamp(3, 3, 417)),
        rule=lambda phy, f: f[129] == {5: 6489600, 9: 7987200}[f[128]],
        extensions={128: (
            private(128, "start-low", (0, 0xffffffff), 20, "Low word of the hardware timestamp", interval=True),
            private(129, "start-high", (0, 255), 0, "High octet of the hardware timestamp", interval=True),
        )}, schedule="absolute-40")

    def address(station, last):
        return bytes(ord(ch) << 1 for ch in station.ljust(6)) + bytes((0x60 | last,))

    hdlc = RadioSpec("AX.25 HDLC frame interface", {2: (
        Parameter(20, (1200, 9600), 1200),
        private(128, "frame-view", (1,), 1, "Address through information, excluding flags and FCS", readonly=True),
    )}, max_rx=330, metadata=(5, 6), observations=2,
        payloads=(address("CQ", 0) + address("TEST", 1) + b"\x03\xf0hello",), samples=(record(6, b"\x01"),))

    gse = RadioSpec("DVB-S2 demultiplexed GSE", {33: (
        private(128, "modcod", (4, 12, 18), 4, "Selected DVB-S2 modulation and coding combination"),
    )}, max_rx=1500, metadata=(5, 128), payloads=(b"demultiplexed GSE PDU",),
        samples=(record(128, NAMESPACE + b"\x04\x01\x01"),))

    fixed = RadioSpec("Fixed-frequency RX", {2: (fixed_frequency(),)})
    presets = RadioSpec("Preset selector only", {2: (
        private(128, "preset", (1, 3, 9), 3, "Factory-defined PHY selector"),
    )})
    gapped = RadioSpec("Discrete tuning holes", {2: (
        Parameter(1, (410000000, 433050000, 434790000, 470000000), 433050000),
        Parameter(22, (0xfffffff6, 0xfffffffd, 0), 0xfffffffd, signed=True),
    )}, metadata=(2, 3, 5), samples=(record(2, pack("<h", -207)) + record(3, pack("<b", -3)),))
    union = RadioSpec("Disjoint tuning windows", {2: (
        Parameter(1, (410000000, 434000000), 433920000, interval=True),
    )}, rule=lambda phy, f: 410000000 <= f[1] <= 411000000 or 433000000 <= f[1] <= 434000000)
    dynamic = RadioSpec("Runtime-dependent parameters", {2: (
        Parameter(1, (433000000, 434000000), 433000000, interval=True, step=12500),
        private(128, "external-clock-trim", (0, 10), 0, "Trim when the external reference is present", interval=True),
        private(129, "offset-half-hz", (0, 9), 0, "Offset in half-hertz ticks", interval=True, step=3),
    )}, dynamic=lambda settings, reference_present: reference_present or settings[128] == 0,
        extensions={128: (private(128, "duration", (1, 0xffffffff), 1000, "Synthetic hardware timer duration",
                                  interval=True, unit=3),)}, schedule="relative")
    formats = RadioSpec("Multiple packet formats", {
        2: (private(128, "format", (1, 2), 1, "Short or long hardware packet format"),),
    }, max_rx=1024, max_tx=1024, payloads=(b"\x00short",), format_limits={1: 64, 2: 1024})

    return {"wmbus": (wmbus,), "oqpsk": (oqpsk,), "sun": (sun,), "ble-coded": (ble,), "zwave": (zwave,),
            "uwb": (uwb,), "ax25": (hdlc,), "dvb-gse": (gse,), "fixed": (fixed,), "gapped": (gapped,),
            "preset-only": (presets,), "range-union": (union,), "dynamic": (dynamic,),
            "formats": (formats,), "tx-only": (replace(fixed, name="TX only", max_rx=0, max_tx=64),),
            "duplex": (replace(fixed, name="Concurrent RX and TX", max_tx=64, concurrent_tx=True),),
            "shared-antenna": tuple(replace(fixed, name=f"Shared antenna {i}", group=1) for i in range(1, 4)),
            "no-readback": (replace(fixed, name="Unavailable readback", readback="none"),),
            "commit-only": (replace(fixed, name="Committed view only", readback="committed"),)}


class Peer:
    """Consumes binary requests and returns complete binary replies/events."""

    def __init__(self, model, radios=None):
        self.radios = fixtures()[model] if radios is None else radios
        self.identity = f"Conformance {model}".encode()
        self.descriptors = [radio.descriptor() for radio in self.radios]
        self.committed = {index: (0, fixed_configuration(radio, next(iter(radio.families))))
                          for index, radio in enumerate(self.radios) if not radio.configurable}
        self.receiving = {}
        self.scheduled = {}
        self.clock = 0
        self.reference_present = False
        self.sequence = 0
        self.requests = []
        self.transmitted = []
        self.transmitted_frames = []

    @staticmethod
    def completion(token, radio, result):
        return bytes((2, token, 3, radio, result))

    def operation_events(self, token, radio, code, detail):
        observation = bytes((2, token, 128, radio)) + NAMESPACE + bytes((code - 127,)) + detail
        return [observation, self.completion(token, radio, 0)]

    def advance(self, ticks):
        self.clock += ticks
        events = []
        for radio, (deadline, token, code, detail) in sorted(self.scheduled.items(), key=lambda item: item[1][0]):
            if self.clock >= deadline:
                del self.scheduled[radio]
                events.extend(self.operation_events(token, radio, code, detail))
        return events

    def receive(self, raw):
        if not 4 <= len(raw) <= 4100:
            return []
        kind, token, code, radio = raw[:4]
        if kind or not token:
            return []
        self.requests.append(raw)
        body = raw[4:]

        def reply(status=0, result=b""):
            return bytes((1, token, code, radio, status)) + result

        if code == 1 and radio == 255:
            return [reply(result=bytes((1, 1, len(self.radios), 0, 1)) + self.identity) if body == b"\x01" else reply(2)]
        if radio >= len(self.radios):
            return [reply(1)]
        spec = self.radios[radio]
        if code == 2:
            offset = int.from_bytes(body, "little")
            data = self.descriptors[radio]
            return [reply(result=pack("<H", len(data)) + data[offset:offset + 37])
                    if len(body) == 2 and offset < len(data) else reply(1)]
        ops = spec.operations()
        if code not in ops:
            return [reply(2)]
        conflict = spec.group and any(other != radio and self.radios[other].group == spec.group
                                      for other in self.receiving)
        if code == 8 and not body:
            unavailable = record(18, bytes(op for op in (3, 4, 6) if op in ops)) if conflict else b""
            state = 2 if radio in self.receiving else 3 if radio in self.scheduled else 0
            return [reply(result=bytes((state,)) + unavailable)]
        if code == 10 and body in (b"\x00", b"\x01"):
            data = self.committed.get(radio)
            return [reply(result=b"\x01" + bytes((data[0],)) + data[1]
                          if data and (body == b"\x00" or spec.readback == "effective") else b"\x00")]
        if code == 7:
            current = self.receiving.get(radio)
            if radio in self.scheduled:
                current = self.scheduled[radio][1]
            if current is None or body != bytes((current,)):
                return [reply(1)]
            self.receiving.pop(radio, None)
            self.scheduled.pop(radio, None)
            return [reply(), self.completion(current, radio, 8)]
        if conflict:
            return [reply(12)]
        if radio in self.scheduled:
            return [reply(3)]
        if code == 3:
            params = spec.families.get(body[0]) if body else None
            if params is None or len(body) != 1 + sum(param.width for param in params):
                return [reply(1)]
            if radio in self.receiving:
                return [reply(3)]
            settings = settings_from(params, body)
            if any(not p.accepts(settings[p.key], settings) for p in params) or (
                    spec.rule is not None and not spec.rule(body[0], settings)):
                return [reply(11)]
            if spec.dynamic is not None and not spec.dynamic(settings, self.reference_present):
                return [reply(8)]
            self.sequence = (self.sequence + 1) % 256
            self.committed[radio] = self.sequence, body
            return [reply(result=bytes((self.sequence,)))]
        current = self.committed.get(radio)
        if code == 4 and not body and current:
            if radio in self.receiving:
                return [reply(3)]
            self.receiving[radio] = token
            params = spec.families[current[1][0]]
            settings = settings_from(params, current[1])
            frames = []
            payloads = spec.payloads
            if spec.format_limits:
                payloads = (bytes(spec.format_limits[settings[spec.format_selector]]),)
            for i, payload in enumerate(payloads):
                meta = record(5, bytes((current[0],))) + spec.samples[i % len(spec.samples)]
                if spec.hardware_fcs:
                    payload, fcs = payload[:-2], payload[-2:]
                    meta += record(6, bytes((fcs == ieee_fcs(payload),)))
                if settings.get(spec.ack_parameter):
                    meta += record(128, NAMESPACE + b"\x02\x01")
                frames.append(bytes((2, token, 1, radio)) + pack("<HB", len(payload), len(meta)) + meta + payload)
            if spec.observations:
                frames.append(bytes((2, token, 2, radio)) + pack("<H", spec.observations))
            return [*frames, reply()]
        if code == 6 and current:
            if radio in self.receiving and not spec.concurrent_tx:
                return [reply(3)]
            if spec.tx_fixed and current[1] != spec.tx_fixed:
                return [reply(5)]
            params = spec.families[current[1][0]]
            settings = settings_from(params, current[1])
            if spec.tx_policy and not spec.tx_policy(current[1][0], settings):
                return [reply(5)]
            limit = spec.format_limits.get(settings.get(spec.format_selector), spec.max_tx)
            if not 1 <= len(body) <= limit:
                return [reply(10)]
            self.transmitted.append((radio, body))
            self.transmitted_frames.append(body + ieee_fcs(body) if spec.hardware_fcs else body)
            return [reply(), self.completion(token, radio, 10)]
        if code in spec.extensions:
            params = spec.extensions[code]
            if len(body) != 4 * len(params) or not current:
                return [reply(1)]
            if radio in self.receiving:
                return [reply(3)]
            values = tuple(value for value, in iter_unpack("<I", body))
            if any(not param.accepts(value, {}) for param, value in zip(params, values)):
                return [reply(10)]
            if spec.schedule == "relative":
                self.scheduled[radio] = self.clock + values[0], token, code, body
            elif spec.schedule == "absolute-40":
                start = values[0] | (values[1] << 32)
                elapsed = (start - self.clock) % (1 << 40)
                if not 0 < elapsed < (1 << 39):
                    return [reply(10)]
                self.scheduled[radio] = self.clock + elapsed, token, code, body
            else:
                return [reply(), *self.operation_events(token, radio, code, b"\x01")]
            return [reply()]
        return [reply(1)]
