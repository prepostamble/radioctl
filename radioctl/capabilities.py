"""Descriptor-driven validation for ordered, canonical parameter words."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from uuid import UUID
import re
import struct

from .abi import MAX_BODY, MAX_DESCRIPTOR, PARAMS, Incompatible, Op, ProtocolError, tlv, tlvs
from . import extensions12 as ext
from .tx_policy import AirtimePolicy, DESCRIPTOR as TX_AIRTIME
from .registry import FEATURES, UNITS, describe, family_name, operation_name


class ConfigurationError(ValueError):
    def __init__(self, code, message, **details):
        self.code = code
        self.details = details
        super().__init__(message)


@dataclass(frozen=True)
class Field:
    id: int
    values: tuple[int, ...]
    ranged: bool = False
    kind: int = 0
    unit: int | None = None
    step: int = 0
    default: int | None = None
    read_only: bool = False
    requires: tuple[int, int] | None = None
    bounds: tuple[int, int] | None = None
    vendor: UUID | None = None
    key: str | None = None
    help: str = ""
    width: int = 4

    def logical(self, value):
        if self.kind == 1 and value >= 1 << 31:
            return value - (1 << 32)
        if self.kind == 2:
            return bool(value)
        return value

    @property
    def limits(self):
        if self.bounds is not None:
            return tuple(self.logical(value) for value in self.bounds)
        if self.kind == 2:
            return (0, 1)
        return tuple(sorted(self.logical(value) for value in self.values))

    def accepts(self, value):
        if type(value) is not int or not 0 <= value < 1 << (8 * self.width):
            return False
        if not (self.values[0] <= value <= self.values[1] if self.ranged else value in self.values):
            return False
        logical = self.logical(value)
        limits = self.limits
        return (self.kind != 2 or value <= 1) and limits[0] <= logical <= limits[-1] and (
            not self.step or (logical - limits[0]) % self.step == 0)

    def encode(self):
        if not self.values or (self.ranged and len(self.values) != 2):
            raise ValueError("Invalid field bounds")
        return bytes((self.id, 0 if self.ranged else len(self.values))) + b"".join(
            PARAMS.pack(value) for value in self.values)

    def annotation(self, scope, owner):
        mask = sum(bit for bit, present in ((1, self.default is not None), (2, self.read_only),
                                           (4, self.requires is not None), (8, self.bounds is not None),
                                           (16, self.vendor is not None)) if present)
        if not (mask or self.kind or self.unit is not None or self.step):
            return b""
        data = struct.pack("<BBBBBBI", scope, owner, self.id, self.kind, mask,
                           255 if self.unit is None else self.unit, self.step)
        if self.default is not None:
            data += PARAMS.pack(self.default)
        if self.requires is not None:
            data += struct.pack("<BI", *self.requires)
        if self.bounds is not None:
            data += struct.pack("<II", *self.bounds)
        if self.vendor is not None:
            name = self.key.encode("ascii")
            data += self.vendor.bytes + bytes((len(name),)) + name + self.help.encode("utf-8")
        return tlv(10, data)


def read_fields(data):
    result = {}
    while data:
        if len(data) < 2:
            raise ProtocolError("Truncated field descriptor")
        key, count = data[:2]
        size = (count or 2) * PARAMS.size
        raw, data = data[2:2 + size], data[2 + size:]
        if not key or key >= 240 or key in result or len(raw) != size:
            raise ProtocolError("Invalid or duplicate field")
        values = tuple(value for value, in PARAMS.iter_unpack(raw))
        if (count == 0 and values[0] > values[1]) or (count and len(set(values)) != count):
            raise ProtocolError("Invalid field constraint")
        result[key] = Field(key, values, count == 0)
    return result


def read_annotation(raw, groups):
    if len(raw) < 10:
        raise ProtocolError("Truncated parameter schema annotation")
    scope, owner, key, kind, flags, unit, step = struct.unpack_from("<BBBBBBI", raw)
    if scope > 1 or owner not in groups[scope] or key not in groups[scope][owner]:
        raise ProtocolError("Parameter annotation references an unknown field")
    if kind not in (0, 1, 2) or flags & ~31 or (unit != 255 and unit not in UNITS):
        raise ProtocolError("Invalid parameter annotation kind, flags or unit")
    at = 10

    def read(fmt):
        nonlocal at
        try:
            result = struct.unpack_from(fmt, raw, at)
        except struct.error as error:
            raise ProtocolError("Truncated parameter annotation member") from error
        at += struct.calcsize(fmt)
        return result

    default = read("<I")[0] if flags & 1 else None
    requires = read("<BI") if flags & 4 else None
    bounds = read("<II") if flags & 8 else None
    vendor, name, help_text = None, None, ""
    if flags & 16:
        vendor_bytes, length = read("<16sB")
        if at + length > len(raw):
            raise ProtocolError("Truncated vendor parameter key")
        try:
            name = raw[at:at + length].decode("ascii")
            help_text = raw[at + length:].decode("utf-8")
        except UnicodeError as error:
            raise ProtocolError("Invalid vendor parameter text") from error
        vendor = UUID(bytes=vendor_bytes)
        if not vendor.int or not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", name) or key < 128:
            raise ProtocolError("Invalid vendor parameter identifier")
        at = len(raw)
    if at != len(raw):
        raise ProtocolError("Trailing parameter annotation bytes")
    original = groups[scope][owner][key]
    return (scope, owner, key), replace(original, kind=kind, unit=None if unit == 255 else unit,
                                       step=step, default=default, read_only=bool(flags & 2),
                                       requires=requires, bounds=bounds, vendor=vendor, key=name, help=help_text)


def check_group(scope, owner, fields):
    names = set()
    for field in fields.values():
        name = describe(scope, owner, field).name
        if name in names or (field.id >= 128 and field.vendor is None):
            raise ProtocolError("Duplicate parameter name or missing vendor namespace")
        names.add(name)
        if field.ranged and field.kind == 1 and field.bounds is None:
            raise ProtocolError("Signed ranges need signed bounds")
        if not any(field.accepts(value) for value in (
                field.bounds or ((0, 1) if field.kind == 2 else field.values))):
            raise ProtocolError("Parameter schema admits no values")
        if field.bounds is not None:
            low, high = (field.logical(value) for value in field.bounds)
            if low > high or not all(field.accepts(value) for value in field.bounds[:1]):
                raise ProtocolError("Invalid semantic bounds")
            high_word = field.bounds[1]
            if not (field.values[0] <= high_word <= field.values[-1] if field.ranged else high_word in field.values):
                raise ProtocolError("Semantic bounds exceed wire bounds")
        if field.default is not None and not field.accepts(field.default):
            raise ProtocolError("Parameter default is outside its constraints")
        if (field.requires is not None or field.read_only) and field.default is None:
            raise ProtocolError("Dependent or read-only field needs a default")
        chain = {field.id}
        ancestor = field
        while ancestor.requires is not None:
            key, value = ancestor.requires
            if key in chain or key not in fields or not fields[key].accepts(value):
                raise ProtocolError("Invalid or cyclic parameter dependency")
            chain.add(key)
            ancestor = fields[key]


@dataclass(frozen=True)
class Configuration:
    family: int
    fields: Mapping[int, int]


@dataclass(frozen=True)
class Capabilities:
    name: str
    max_rx: int
    max_tx: int
    families: Mapping
    operations: Mapping
    metadata: frozenset
    observations: int
    tx_fixed: Configuration | None
    tx_quiet_ms: int | None
    tx_max_dbm: int | None
    tx_requires_rx: bool
    resource_group: int | None = None
    max_request: int = MAX_BODY
    required_features: frozenset = frozenset()
    vendor_extensions: tuple = ()
    vendor_operations: Mapping | None = None
    physical_families: Mapping | None = None
    upgrade_minor: int | None = None
    constraints: tuple = ()
    channel_plans: tuple = ()
    packet_formats: tuple = ()
    readback: int = 0
    minor: int | None = None
    tx_airtime: AirtimePolicy | None = None

    @property
    def immutable(self):
        if self.minor is None or self.minor < 2 or Op.CONFIGURE in self.operations:
            return None
        family, schema = next(iter(self.families.items()))
        return Configuration(family, MappingProxyType({key: field.default for key, field in schema.items()}))

    def supports_readback(self, effective=False):
        return bool(self.readback & (2 if effective else 1))

    def family(self, family):
        if type(family) is not int or family not in self.families:
            raise ConfigurationError("unsupported_modulation", f"Unsupported modulation family {family!r}",
                                     requested=family, permitted=[family_name(key) for key in self.families])
        return self.families[family]

    def encode_configuration(self, config, operation=0):
        fields = self.family(config.family)
        result = bytes((config.family,)) + encode_fields(fields, config.fields, 0, config.family)
        ext.validate_policy(self, config, operation)
        return result

    def decode_configuration(self, data):
        if not data or data[0] not in self.families:
            raise ProtocolError("Unknown effective modulation")
        schema = self.families[data[0]]
        size = 1 + sum(field.width for field in schema.values())
        if len(data) != size:
            raise ProtocolError("Invalid effective configuration length")
        reader = ext.Reader(data[1:])
        config = Configuration(data[0], MappingProxyType({key: reader.number(field.width) for key, field in schema.items()}))
        try:
            self.encode_configuration(config)
        except ConfigurationError as error:
            raise ProtocolError("Effective configuration violates descriptor") from error
        return config

    def require_operation(self, op):
        if op not in self.operations:
            if op in (Op.RX, Op.ACQUIRE) and self.max_tx and not ({Op.RX, Op.ACQUIRE} & self.operations.keys()):
                raise ConfigurationError("unsupported_operation", "This radio supports transmission only",
                                         operation=operation_name(op))
            raise ConfigurationError("unsupported_operation", f"Radio does not support {operation_name(op)}",
                                     operation=operation_name(op))

    def encode_arguments(self, op, arguments):
        self.require_operation(op)
        return encode_fields(self.operations[op], arguments, 1, op)

    def packet_format(self, config, operation):
        if config is None:
            return None
        return next((fmt for fmt in self.packet_formats if fmt.family == config.family and fmt.operation == operation
                     and fmt.selector == config.fields.get(fmt.field, 0)), None)

    def validate_tx(self, config, payload):
        self.validate_tx_size(config, len(payload))

    def validate_tx_size(self, config, length):
        self.require_operation(Op.TX)
        if not 1 <= length <= self.max_tx:
            raise ConfigurationError("out_of_range", f"TX payload must be 1–{self.max_tx} bytes",
                                     parameter="payload", requested=length, permitted=(1, self.max_tx))
        if self.tx_fixed is not None and config != self.tx_fixed:
            raise ConfigurationError("firmware_policy", "TX requires the manufacturer-enforced configuration",
                                     permitted=dict(self.tx_fixed.fields))
        if self.constraints or self.channel_plans or self.packet_formats or (config is not None and self.tx_max_dbm is not None):
            if config is None:
                raise ConfigurationError("configuration_unavailable", "Configure the radio before transmitting")
            self.encode_configuration(config, Op.TX)
        fmt = self.packet_format(config, Op.TX)
        if fmt is not None and length > fmt.interface_max:
            raise ConfigurationError("packet_length", f"Format {fmt.name} permits at most {fmt.interface_max} bytes",
                                     parameter="payload", requested=length, format=fmt.name,
                                     maximum=fmt.interface_max, unit="bytes")


def encode_fields(schema, values, scope=0, owner=0):
    if any(type(key) is not int or key not in schema for key in values):
        bad = [key for key in values if type(key) is not int or key not in schema]
        raise ConfigurationError("unsupported_parameter", f"Unsupported parameter IDs: {bad}", parameters=bad)
    words = []
    for key, field in schema.items():
        name = describe(scope, owner, field).name
        if key not in values:
            raise ConfigurationError("missing_parameter", f"Supply a value for {name}", parameter=name)
        value = values[key]
        if not field.accepts(value):
            raise ConfigurationError("out_of_range", f"{name} is outside the device's advertised limits",
                                     parameter=name, requested=value, permitted=field.limits,
                                     unit=describe(scope, owner, field).unit, step=field.step)
        if field.read_only and value != field.default:
            raise ConfigurationError("read_only", f"{name} is read-only", parameter=name,
                                     requested=value, permitted=field.default)
        if field.requires is not None:
            parent, expected = field.requires
            if not field_active(schema, field, values) and value != field.default:
                dependency = describe(scope, owner, schema[parent]).name
                raise ConfigurationError("invalid_combination", f"{name} is only available when {dependency} is {expected}",
                                         parameter=name, dependency=dependency, required=expected)
        words.append(value.to_bytes(field.width, "little"))
    return b"".join(words)


def field_active(schema, field, values):
    while field.requires is not None:
        parent, expected = field.requires
        if values.get(parent) != expected:
            return False
        field = schema[parent]
    return True


def read_descriptor(data, *, minor=None):
    if not data or len(data) > MAX_DESCRIPTOR:
        raise ProtocolError("Invalid descriptor size")
    families, operations, physical, single = {}, {}, {}, {}
    annotations, extensions, defaults, modern = [], [], [], {}
    for tag, value in tlvs(data):
        if tag == 0 and minor != 0:
            raise ProtocolError("Reserved descriptor tag zero")
        if tag in (2, 3):
            target = families if tag == 2 else operations
            if not value or not 1 <= value[0] < 240 or value[0] in target:
                raise ProtocolError("Invalid or duplicate family/operation")
            target[value[0]] = read_fields(value[1:])
        elif tag in (1, 4, 5, 6, 7, 8, 9, 11, 12, ext.UPGRADE, TX_AIRTIME):
            if tag in single:
                raise ProtocolError("Duplicate descriptor record")
            single[tag] = value
        elif tag == 10:
            annotations.append(value)
        elif tag == 13:
            if len(value) < 18 or not any(value[:16]):
                raise ProtocolError("Invalid vendor extension record")
            extension = (UUID(bytes=value[:16]), int.from_bytes(value[16:18], "little"), value[18:])
            if any(prior[:2] == extension[:2] for prior in extensions):
                raise ProtocolError("Duplicate vendor extension record")
            extensions.append(extension)
        elif tag == 14:
            defaults.append(value)
        elif tag == 15:
            if not value or not value[0] or value[0] in physical:
                raise ProtocolError("Invalid or duplicate descriptive PHY record")
            physical[value[0]] = read_fields(value[1:])
        elif ext.WIDE_FREQUENCY <= tag <= ext.CONFIRMATION and minor is not None and minor >= 2:
            modern.setdefault(tag, []).append(value)
        elif tag >= 192 and minor != 0:
            raise Incompatible(f"Unknown mandatory descriptor tag {tag}")
    required = frozenset(single.get(9, ()))
    if unknown := required - FEATURES.keys():
        raise Incompatible(f"Unknown mandatory features: {sorted(unknown)}")
    limits = single.get(1, b"")
    if len(limits) < 5 or not families or not operations:
        raise ProtocolError("Missing radio identity, PHY or operations")
    max_rx, max_tx = struct.unpack_from("<HH", limits)
    try:
        name = limits[4:].decode("utf-8")
    except UnicodeError as error:
        raise ProtocolError("Invalid radio name") from error
    if not name.isprintable() or bool(max_tx) != (Op.TX in operations):
        raise ProtocolError("Invalid radio name or inconsistent TX capability")
    if minor == 1:
        if not {Op.CONFIGURE, Op.STATUS, Op.CANCEL} <= operations.keys() or not ({Op.RX, Op.ACQUIRE} & operations.keys()):
            raise Incompatible("ABI 1.1 baseline operations are missing")
        if not max_rx or max_rx > MAX_BODY - 258 or max_tx > MAX_BODY:
            raise ProtocolError("Packet limits exceed ABI frame limits")
    if minor is not None and minor >= 2:
        if Op.STATUS not in operations or not set(ext.RADIO_OPS) & operations.keys():
            raise Incompatible("ABI 1.2 requires status and at least one of RX, ACQUIRE or TX")
        if (bool(max_rx) != bool({Op.RX, Op.ACQUIRE} & operations.keys()) or max_rx > MAX_BODY - 258
                or max_tx > MAX_BODY or (Op.RX in operations and Op.CANCEL not in operations)):
            raise ProtocolError("Invalid direction limits or continuous-RX cancellation")
        if any(operations.get(op) for op in (Op.CONFIGURE, Op.CANCEL, Op.STATUS, Op.RSSI, Op.READ_CONFIG,
                                            Op.SLEEP, Op.TX)):
            raise ProtocolError("Fixed request operation cannot have argument words")
    if ext.UPGRADE in single and (single[ext.UPGRADE] != b"\x02" or minor == 2):
        raise ProtocolError("Invalid ABI upgrade advertisement")
    groups = (families, operations)
    seen = set()
    for value in annotations:
        address, annotated = read_annotation(value, groups)
        if address in seen:
            raise ProtocolError("Duplicate parameter schema annotation")
        seen.add(address)
        scope, owner, key = address
        groups[scope][owner][key] = annotated
    default_families = set()
    for raw in defaults:
        if not raw or raw[0] not in families:
            raise ProtocolError("Default configuration references an unknown family")
        owner = raw[0]
        if owner in default_families:
            raise ProtocolError("Duplicate family defaults")
        default_families.add(owner)
        fields = families[owner]
        if len(raw) != 1 + len(fields) * PARAMS.size:
            raise ProtocolError("Invalid default configuration size")
        for key, (value,) in zip(fields, PARAMS.iter_unpack(raw[1:])):
            if fields[key].default is not None:
                raise ProtocolError("Duplicate parameter default")
            fields[key] = replace(fields[key], default=value)
    ext.merge_frequencies(modern.get(ext.WIDE_FREQUENCY, ()), families, physical, default_families)
    for scope, group in enumerate(groups):
        for owner, fields in group.items():
            check_group(scope, owner, fields)
            group[owner] = MappingProxyType(fields)
    for family, fields in physical.items():
        for key, limits in fields.items():
            effective = families.get(family, {}).get(key)
            if effective is None:
                continue
            if effective.ranged:
                lo, hi = effective.values
                step = (effective.step or 1) if effective.width == 8 else 1
                hi = lo + ((hi - lo) // step) * step
                fits = (limits.accepts(lo) and limits.accepts(hi) if limits.ranged else
                        sum(lo <= item <= hi and (item - lo) % step == 0 for item in limits.values) == (hi - lo) // step + 1)
            else:
                fits = all(limits.accepts(item) for item in effective.values)
            if not fits:
                raise ProtocolError("Permitted settings exceed the descriptive hardware envelope")
        physical[family] = MappingProxyType(fields)
    fixed = None
    if 5 in single:
        value = single[5]
        if not max_tx or not value or value[0] not in families:
            raise ProtocolError("Invalid TX restriction")
        schema = families[value[0]]
        if any(field.width != 4 for field in schema.values()) or len(value) != 1 + len(schema) * PARAMS.size:
            raise ProtocolError("Invalid fixed TX configuration")
        settings = dict(zip(schema, (word for word, in PARAMS.iter_unpack(value[1:]))))
        try:
            encode_fields(schema, settings, 0, value[0])
        except ValueError as error:
            raise ProtocolError("TX restriction is outside physical limits") from error
        fixed = Configuration(value[0], MappingProxyType(settings))
    quiet = power = None
    if 6 in single:
        if len(single[6]) != 6 or not max_tx:
            raise ProtocolError("Invalid TX limits")
        quiet, power = struct.unpack("<Ih", single[6])
    airtime = AirtimePolicy.decode(single[TX_AIRTIME]) if TX_AIRTIME in single else None
    if ((airtime is None) != (Op.TX_POLICY not in operations)
            or airtime is not None and (operations[Op.TX_POLICY] or not max_tx or quiet != 0)):
        raise ProtocolError("Inconsistent TX airtime policy and operations")
    if 7 in single and len(single[7]) != 2:
        raise ProtocolError("Invalid observation mask")
    if 8 in single and (single[8] != b"\x01" or not max_tx or Op.RX not in operations):
        raise ProtocolError("Invalid TX lifecycle restriction")
    if 11 in single and (len(single[11]) != 1 or not single[11][0]):
        raise ProtocolError("Invalid shared resource group")
    if 12 in single and len(single[12]) != 2:
        raise ProtocolError("Invalid request size record")
    maximum = int.from_bytes(single.get(12, struct.pack("<H", MAX_BODY)), "little")
    if not 1 <= maximum <= MAX_BODY or maximum < max_tx:
        raise ProtocolError("Invalid maximum request size")
    if ((1 in required and not (annotations or defaults or modern.get(ext.WIDE_FREQUENCY)))
            or (2 in required and Op.READ_CONFIG not in operations) or (3 in required and 11 not in single)):
        raise Incompatible("Mandatory feature is missing its operation or declaration")
    vendor_operations = {}
    for namespace, local, value in extensions:
        # Local extension record zero defines negotiated vendor operation aliases.
        if local == 0:
            if len(value) % 3:
                raise ProtocolError("Truncated vendor operation mapping")
            for code, operation in struct.iter_unpack("<BH", value):
                if not 128 <= code < 240 or code not in operations or code in vendor_operations or (
                        namespace, operation) in vendor_operations.values():
                    raise ProtocolError("Invalid or duplicate vendor operation mapping")
                vendor_operations[code] = (namespace, operation)
    if minor is not None and minor >= 1 and any(code >= 128 and code not in vendor_operations for code in operations):
        raise ProtocolError("Vendor operation lacks a namespace")
    rules, plans, formats = ext.parse_policy(modern, families, physical, operations, max_rx, max_tx)
    readback = 0
    if Op.READ_CONFIG in operations:
        readback = 3 | (4 if minor != 2 and Op.RX in operations else 0)
    if confirmation := modern.get(ext.CONFIRMATION):
        if (len(confirmation) != 1 or len(confirmation[0]) != 1 or not readback
                or confirmation[0][0] not in (1, 3, 7)
                or (confirmation[0][0] == 7 and not {Op.RX, Op.CANCEL} <= operations.keys())):
            raise ProtocolError("Invalid confirmation declaration")
        readback = confirmation[0][0]
    caps = Capabilities(name, max_rx, max_tx, MappingProxyType(families), MappingProxyType(operations),
                        frozenset(single.get(4, ())), int.from_bytes(single.get(7, b""), "little"),
                        fixed, quiet, power, 8 in single, single.get(11, b"\x00")[0] or None, maximum,
                        required, tuple(extensions), MappingProxyType(vendor_operations), MappingProxyType(physical),
                        2 if ext.UPGRADE in single else None, rules, plans, formats, readback, minor, airtime)
    if minor == 2:
        if Op.CONFIGURE not in operations and (len(families) != 1 or
                any(not field.read_only for schema in families.values() for field in schema.values())):
            raise ProtocolError("Without CONFIGURE a radio must have one immutable PHY")
        acquisition_words = sum(field.width for field in operations.get(Op.ACQUIRE, {}).values())
        for family, schema in families.items():
            size = 1 + sum(field.width for field in schema.values())
            if ((Op.CONFIGURE in operations and size > maximum)
                    or (Op.ACQUIRE in operations and size + acquisition_words > maximum)):
                raise ProtocolError("Configuration exceeds advertised request size")
            if all(field.default is not None for field in schema.values()):
                defaults = Configuration(family, {key: field.default for key, field in schema.items()})
                try:
                    caps.encode_configuration(defaults)
                except ConfigurationError as error:
                    raise ProtocolError("Invalid default configuration") from error
        if fixed:
            try:
                caps.encode_configuration(fixed, Op.TX)
            except ConfigurationError as error:
                raise ProtocolError("Contradictory fixed TX configuration") from error
    return caps


def make_descriptor(name, max_rx, max_tx, families, operations, supported_metadata=(),
                    observations=0, tx_fixed=None, tx_limits=None, tx_requires_rx=False, *,
                    defaults=(), resource_group=None, max_request=None, required=(), extensions=(), physical_families=(),
                    minor=None, upgrade_minor=None, constraints=(), channel_plans=(), packet_formats=(), confirmation=None,
                    tx_airtime=None):
    """Generate firmware ROM bytes using the same validator as discovery."""
    records = [tlv(1, struct.pack("<HH", max_rx, max_tx) + name.encode())]
    for tag, entries in ((2, families), (3, operations)):
        for code, fields in entries.items():
            records.append(tlv(tag, bytes((code,)) + b"".join(field.encode() for field in fields if field.width == 4)))
            for position, field in enumerate(fields):
                if field.width == 4:
                    records.append(field.annotation(tag - 2, code))
                elif minor == 2 and tag == 2 and field.width == 8:
                    records.append(ext.frequency_record(0, code, position, field))
                else:
                    raise ValueError("Extended words require an ABI 1.2 frequency declaration")
    records.append(tlv(4, bytes(supported_metadata)))
    if observations:
        records.append(tlv(7, struct.pack("<H", observations)))
    for tag, configs in ((5, (tx_fixed,) if tx_fixed else ()), (14, defaults)):
        for config in configs:
            records.append(tlv(tag, bytes((config.family,)) + b"".join(
                PARAMS.pack(config.fields[field.id]) for field in families[config.family])))
    if tx_limits is not None:
        records.append(tlv(6, struct.pack("<Ih", *tx_limits)))
    if tx_requires_rx:
        records.append(tlv(8, b"\x01"))
    if required:
        records.append(tlv(9, bytes(required)))
    if resource_group is not None:
        records.append(tlv(11, bytes((resource_group,))))
    if max_request is not None:
        records.append(tlv(12, struct.pack("<H", max_request)))
    for namespace, extension, payload in extensions:
        records.append(tlv(13, namespace.bytes + struct.pack("<H", extension) + payload))
    for family, fields in dict(physical_families).items():
        records.append(tlv(15, bytes((family,)) + b"".join(field.encode() for field in fields if field.width == 4)))
        for field in fields:
            if field.width != 4:
                if minor != 2 or field.width != 8:
                    raise ValueError("Extended physical frequencies require ABI 1.2")
                records.append(ext.frequency_record(1, family, 0, field))
    if tx_airtime is not None:
        records.append(tlv(TX_AIRTIME, tx_airtime.encode()))
    if upgrade_minor is not None:
        records.append(tlv(ext.UPGRADE, bytes((upgrade_minor,))))
    if constraints or channel_plans or packet_formats or confirmation is not None:
        if minor != 2:
            raise ValueError("Conditional capabilities require ABI 1.2")
        schema = {family: {field.id: field for field in fields} for family, fields in families.items()}
        records.extend(ext.constraint_record(rule, schema[rule.family]) for rule in constraints)
        records.extend(map(ext.plan_record, channel_plans))
        records.extend(map(ext.format_record, packet_formats))
        if confirmation is not None:
            records.append(tlv(ext.CONFIRMATION, bytes((confirmation,))))
    data = b"".join(records)
    read_descriptor(data, minor=minor)
    return data
