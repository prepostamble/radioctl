"""Bounded ABI 1.2 descriptor records and configuration policy."""

from dataclasses import dataclass
from itertools import product
import math
import re
import struct

from .abi import ProtocolError, Op, tlv
from .registry import describe, family_name, operation_name

UPGRADE = 16
WIDE_FREQUENCY = 17
CONSTRAINT = 18
CHANNEL_PLAN = 19
PACKET_FORMAT = 20
CONFIRMATION = 21
HELLO_MINOR_DETAIL = 126

RADIO_OPS = (Op.RX, Op.ACQUIRE, Op.TX)
MAX_RULES = 32
MAX_PARTITIONS = 256
MAX_GUARDS = 4
MAX_CHOICES = 16
MAX_PLANS = 16
MAX_FORMATS = 24
NAMES = re.compile(r"[a-z][a-z0-9_-]{0,31}")
PACKET_HEADER = struct.Struct("<BBBIHHHBB")


@dataclass(frozen=True)
class Constraint:
    family: int
    operation: int
    field: int
    when: tuple
    ranges: tuple

    def matches(self, settings):
        return all(settings.get(key) == value for key, value in self.when)


@dataclass(frozen=True)
class ChannelPlan:
    family: int
    selector: int
    name: str
    channels: tuple


@dataclass(frozen=True)
class PacketFormat:
    family: int
    operation: int
    field: int
    selector: int
    payload_max: int
    interface_max: int
    frame_max: int
    generated: int
    stripped: int
    name: str


class Reader:
    def __init__(self, data):
        self.data = data

    def take(self, size):
        if len(self.data) < size:
            raise ProtocolError("Truncated ABI 1.2 descriptor member")
        chunk, self.data = self.data[:size], self.data[size:]
        return chunk

    def number(self, size=1):
        return int.from_bytes(self.take(size), "little")

    def name(self):
        try:
            value = self.take(self.number()).decode("ascii")
        except UnicodeError as error:
            raise ProtocolError("Invalid descriptor label") from error
        if not NAMES.fullmatch(value):
            raise ProtocolError("Invalid descriptor label")
        return value

    def end(self):
        if self.data:
            raise ProtocolError("Trailing ABI 1.2 descriptor bytes")


def name_bytes(value):
    raw = value.encode("ascii")
    return bytes((len(raw),)) + raw


def read_frequency(raw):
    from .capabilities import Field
    reader = Reader(raw)
    scope, family, position, count, flags = reader.take(5)
    step = reader.number(8)
    if (scope not in (0, 1) or not 1 <= family < 240 or count > MAX_CHOICES or flags & ~3
            or (scope == 1 and (position or step or flags)) or (flags == 2)):
        raise ProtocolError("Invalid extended frequency header")
    values = tuple(reader.number(8) for _ in range(count or 2))
    default = reader.number(8) if flags & 1 else None
    reader.end()
    if not all(values) or (count and len(set(values)) != len(values)) or (not count and values[0] > values[1]):
        raise ProtocolError("Invalid extended frequency domain")
    return scope, family, position, Field(1, values, not count, step=step, default=default,
                                          read_only=bool(flags & 2), width=8)


def frequency_record(scope, family, position, field):
    if field.id != 1 or field.kind or field.unit not in (None, 1) or field.requires or field.bounds or field.vendor:
        raise ValueError("Extended field must be unsigned canonical frequency")
    bits = (field.default is not None) | (2 if field.read_only else 0)
    raw = bytes((scope, family, position, 0 if field.ranged else len(field.values), bits))
    raw += field.step.to_bytes(8, "little") + b"".join(value.to_bytes(8, "little") for value in field.values)
    if field.default is not None:
        raw += field.default.to_bytes(8, "little")
    return tlv(WIDE_FREQUENCY, raw)


def merge_frequencies(entries, families, physical, default_families):
    seen = set()
    for raw in entries:
        scope, family, position, field = read_frequency(raw)
        if (scope, family) in seen or family not in families:
            raise ProtocolError("Duplicate or unknown extended frequency owner")
        seen.add((scope, family))
        target = physical.setdefault(family, {}) if scope else families[family]
        if not scope and family in default_families:
            raise ProtocolError("Extended frequency families require individual defaults")
        if mirror := target.get(1):
            # A mirror describes exactly the u32 projection of the wider field.
            maximum = 0xffffffff
            if field.ranged and field.values[0] <= maximum:
                projection = field.values[0], min(field.values[1], maximum)
            elif field.ranged:
                projection = ()
            else:
                projection = tuple(value for value in field.values if value <= maximum)
            default = field.default if field.default is not None and field.default <= maximum else None
            if (mirror.kind or mirror.unit not in (None, 1) or mirror.requires or mirror.bounds or mirror.vendor
                    or (mirror.values, mirror.ranged, mirror.step, mirror.default, mirror.read_only)
                    != (projection, field.ranged, field.step, default, field.read_only)
                    or (not scope and list(target).index(1) != position)):
                raise ProtocolError("Conflicting legacy and extended frequency")
            target[1] = field
        else:
            fields = list(target.items())
            if position > len(fields):
                raise ProtocolError("Invalid extended frequency position")
            fields.insert(position, (1, field))
            target.clear()
            target.update(fields)


def field_for(schema, key):
    if key not in schema:
        raise ProtocolError("ABI 1.2 record references an unknown parameter")
    return schema[key]


def field_value(reader, field):
    value = reader.number(field.width)
    if not field.accepts(value) or (field.read_only and value != field.default):
        raise ProtocolError("ABI 1.2 operand violates parameter limits")
    return value


def read_constraint(raw, families, operations):
    reader = Reader(raw)
    family, op, subject, guards, kind, count = reader.take(6)
    if (family not in families or (op and (op not in RADIO_OPS or op not in operations))
            or guards > MAX_GUARDS or kind not in (0, 1, 2) or not 1 <= count <= MAX_CHOICES
            or (kind == 0 and count != 1)):
        raise ProtocolError("Invalid conditional rule header")
    schema = families[family]
    field = field_for(schema, subject)
    when = {}
    for _ in range(guards):
        if reader.number() != 1:
            raise ProtocolError("Unknown conditional predicate")
        key = reader.number()
        if key == subject or key in when:
            raise ProtocolError("Invalid conditional guard reference")
        when[key] = field_value(reader, field_for(schema, key))
    ranges = []
    for _ in range(count):
        low = field.logical(field_value(reader, field))
        high = low if kind == 1 else field.logical(field_value(reader, field))
        if low > high or (ranges and low <= ranges[-1][1]):
            raise ProtocolError("Overlapping or unordered permitted values")
        ranges.append((low, high))
    reader.end()
    return Constraint(family, op, subject, tuple(sorted(when.items())), tuple(ranges))


def constraint_record(rule, schema):
    field = schema[rule.field]
    discrete = all(lo == hi for lo, hi in rule.ranges)
    kind = 1 if discrete else 0 if len(rule.ranges) == 1 else 2
    raw = bytes((rule.family, rule.operation, rule.field, len(rule.when), kind, len(rule.ranges)))

    def word(value, parameter):
        return (value & ((1 << (parameter.width * 8)) - 1)).to_bytes(parameter.width, "little") if (
            parameter.kind == 1 and -(1 << 31) <= value < 0) else value.to_bytes(parameter.width, "little")

    raw += b"".join(bytes((1, key)) + word(value, schema[key]) for key, value in sorted(rule.when))
    for lo, hi in rule.ranges:
        raw += word(lo, field)
        if not discrete:
            raw += word(hi, field)
    return tlv(CONSTRAINT, raw)


def intersections(left, right):
    result = []
    i = j = 0
    while i < len(left) and j < len(right):
        a, b = left[i]
        c, d = right[j]
        if a <= d and c <= b:
            result.append((max(a, c), min(b, d)))
        if b <= d:
            i += 1
        else:
            j += 1
    return tuple(result)


def cardinality(field):
    if field.read_only:
        return 1
    if not field.ranged:
        return sum(field.accepts(value) for value in field.values)
    lo, *_, hi = field.limits
    return (hi - lo) // (field.step or 1) + 1


def allowed_value(field, value):
    return field.accepts(value) and (not field.read_only or value == field.default)


def check_constraints(rules, families, operations):
    if len(set(rules)) != len(rules):
        raise ProtocolError("Duplicate conditional restriction")
    for family, subject in {(r.family, r.field) for r in rules}:
        for op in (0, *(operation for operation in RADIO_OPS if operation in operations)):
            group = [r for r in rules if (r.family, r.field) == (family, subject) and r.operation in (0, op)]
            partitions = {}
            for rule in group:
                for key, value in rule.when:
                    partitions.setdefault(key, set()).add(value)
            samples = [tuple(values) + ((None,) if cardinality(families[family][key]) > len(values) else ())
                       for key, values in partitions.items()]
            if math.prod(map(len, samples)) > MAX_PARTITIONS:
                raise ProtocolError("Conditional rule partition limit exceeded")
            for combination in product(*samples):
                settings = dict(zip(partitions, combination))
                allowed = None
                for rule in group:
                    if rule.matches(settings):
                        allowed = rule.ranges if allowed is None else intersections(allowed, rule.ranges)
                        if not allowed:
                            raise ProtocolError("Contradictory conditional restrictions")


def read_plan(raw, families, physical):
    reader = Reader(raw)
    family, = reader.take(1)
    selector = reader.number(4)
    name = reader.name()
    count = reader.number()
    if family not in families or not 1 <= count <= MAX_CHOICES:
        raise ProtocolError("Invalid channel plan size or family")
    schema = families[family]
    channel = field_for(schema, 23)
    plan = schema.get(24)
    if (channel.kind or channel.requires or (plan and (plan.kind or plan.ranged or plan.requires
            or not allowed_value(plan, selector))) or (plan is None and selector)):
        raise ProtocolError("Invalid channel plan selectors")
    channels = [(field_value(reader, channel), reader.number(8)) for _ in range(count)]
    frequency = schema.get(1)
    hardware_frequency = physical.get(family, {}).get(1)
    if len(dict(channels)) != count or any(not hz or any(
            field is not None and not allowed_value(field, hz) for field in (frequency, hardware_frequency))
            for _, hz in channels):
        raise ProtocolError("Invalid channel frequency mapping")
    reader.end()
    return ChannelPlan(family, selector, name, tuple(channels))


def plan_record(plan):
    data = struct.pack("<BI", plan.family, plan.selector) + name_bytes(plan.name) + bytes((len(plan.channels),))
    return tlv(CHANNEL_PLAN, data + b"".join(struct.pack("<IQ", *pair) for pair in plan.channels))


def read_format(raw, families, operations, max_rx, max_tx):
    reader = Reader(raw)
    values = PACKET_HEADER.unpack(reader.take(PACKET_HEADER.size))
    fmt = PacketFormat(*values, reader.name())
    reader.end()
    if (fmt.family not in families or fmt.operation not in RADIO_OPS or fmt.operation not in operations
            or not 1 <= fmt.interface_max <= (max_tx if fmt.operation == Op.TX else max_rx)
            or fmt.payload_max > fmt.interface_max or (fmt.field == 0 and fmt.selector)):
        raise ProtocolError("Invalid packet format limits")
    sending = fmt.operation == Op.TX
    overhead = fmt.generated if sending else fmt.stripped
    if (fmt.stripped if sending else fmt.generated) or (
            fmt.frame_max and fmt.frame_max < fmt.interface_max + (0 if overhead == 255 else overhead)):
        raise ProtocolError("Invalid packet framing overhead")
    if fmt.field:
        selector = field_for(families[fmt.family], fmt.field)
        if selector.kind or selector.ranged or selector.requires or not allowed_value(selector, fmt.selector):
            raise ProtocolError("Invalid packet format selector")
    return fmt


def format_record(fmt):
    return tlv(PACKET_FORMAT, PACKET_HEADER.pack(fmt.family, fmt.operation, fmt.field, fmt.selector,
                                                fmt.payload_max, fmt.interface_max, fmt.frame_max,
                                                fmt.generated, fmt.stripped) + name_bytes(fmt.name))


def check_selectors(entries, families, *, plan=False):
    groups = {}
    for entry in entries:
        group = (entry.family,) if plan else (entry.family, entry.operation)
        groups.setdefault(group, []).append(entry)
    for group, items in groups.items():
        schema = families[group[0]]
        selectors = {item.selector for item in items}
        fields = {24 if 24 in schema else 0} if plan else {item.field for item in items}
        if len(fields) != 1 or len(selectors) != len(items) or len({item.name for item in items}) != len(items):
            raise ProtocolError("Duplicate or conflicting selectors")
        key = fields.pop()
        expected = {value for value in schema[key].values if allowed_value(schema[key], value)} if key else {0}
        if selectors != expected:
            raise ProtocolError("Incomplete selector table")


def parse_policy(records, families, physical, operations, max_rx, max_tx):
    for tag, limit in ((CONSTRAINT, MAX_RULES), (CHANNEL_PLAN, MAX_PLANS), (PACKET_FORMAT, MAX_FORMATS)):
        if len(records.get(tag, ())) > limit:
            raise ProtocolError("ABI 1.2 descriptor table limit exceeded")
    rules = tuple(read_constraint(raw, families, operations) for raw in records.get(CONSTRAINT, ()))
    plans = tuple(read_plan(raw, families, physical) for raw in records.get(CHANNEL_PLAN, ()))
    formats = tuple(read_format(raw, families, operations, max_rx, max_tx) for raw in records.get(PACKET_FORMAT, ()))
    check_constraints(rules, families, operations)
    check_selectors(plans, families, plan=True)
    check_selectors(formats, families)
    return rules, plans, formats


def validate_policy(caps, config, operation):
    from .capabilities import ConfigurationError
    schema = caps.families[config.family]
    settings = config.fields
    if operation == Op.TX and caps.tx_max_dbm is not None and 22 in schema:
        power = schema[22].logical(settings[22])
        if power > caps.tx_max_dbm:
            raise ConfigurationError("firmware_policy", f"TX power exceeds the manufacturer limit of {caps.tx_max_dbm} dBm",
                                     parameter="tx-power", requested=power, maximum=caps.tx_max_dbm, unit="dBm")
    for plan in caps.channel_plans:
        if plan.family != config.family or plan.selector != settings.get(24, 0):
            continue
        channels = dict(plan.channels)
        channel = settings[23]
        if channel not in channels:
            raise ConfigurationError("channel", f"Channel {channel} is outside {plan.name}",
                                     parameter="channel", requested=channel, permitted=tuple(channels), plan=plan.name)
        if 1 in schema and settings[1] != channels[channel]:
            raise ConfigurationError("channel", f"Frequency must match channel {channel} in {plan.name}",
                                     parameter="frequency", requested=settings[1], permitted=(channels[channel],),
                                     plan=plan.name, channel=channel, unit="Hz")
    for rule in caps.constraints:
        if rule.family != config.family or rule.operation not in (0, operation) or not rule.matches(settings):
            continue
        value = schema[rule.field].logical(settings[rule.field])
        if not any(lo <= value <= hi for lo, hi in rule.ranges):
            label = describe(0, rule.family, schema[rule.field])
            when = {describe(0, rule.family, schema[key]).name: schema[key].logical(word) for key, word in rule.when}
            condition = ", ".join(f"{name}={setting}" for name, setting in when.items())
            raise ConfigurationError("invalid_combination",
                                     f"{label.name} is outside its conditional limits"
                                     + (f" when {condition}" if condition else ""),
                                     parameter=label.name, requested=value, permitted=rule.ranges, unit=label.unit,
                                     when=when, operation=operation_name(operation) if operation else None)


def policy_rows(caps):
    def parameter(family, key):
        return describe(0, family, caps.families[family][key]).name

    return {
        "constraints": [{"modulation": family_name(rule.family),
                         "operation": operation_name(rule.operation) if rule.operation else "all",
                         "parameter": parameter(rule.family, rule.field), "permitted": rule.ranges,
                         "when": {parameter(rule.family, key): caps.families[rule.family][key].logical(value)
                                  for key, value in rule.when}} for rule in caps.constraints],
        "channel_plans": [{"modulation": family_name(plan.family), "selector": plan.selector,
                           "name": plan.name, "channels_hz": dict(plan.channels)} for plan in caps.channel_plans],
        "packet_formats": [{**vars(fmt), "operation": operation_name(fmt.operation),
                            "modulation": family_name(fmt.family),
                            "parameter": parameter(fmt.family, fmt.field) if fmt.field else None}
                           for fmt in caps.packet_formats],
    }
