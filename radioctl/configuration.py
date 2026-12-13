"""Resolve portable names and exact quantities against discovered device limits."""

from collections.abc import Mapping
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType
import re

from .capabilities import Configuration, ConfigurationError, encode_fields, field_active
from .registry import describe, family_name


QUANTITY = re.compile(r"([+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+))\s*([A-Za-zµ/]+)?", re.ASCII)
SCALES = {
    "Hz": {"Hz": 1, "kHz": 1000, "MHz": 1000000, "GHz": 1000000000},
    "ms": {"us": Fraction(1, 1000), "µs": Fraction(1, 1000), "ms": 1, "s": 1000},
    "us": {"us": 1, "µs": 1, "ms": 1000, "s": 1000000},
    "dBm": {"dBm": 1},
    "bit/s": {"bit/s": 1, "kbit/s": 1000, "Mbit/s": 1000000},
    "symbols": {"symbols": 1, "symbol": 1},
    "ppm": {"ppm": 1},
}


def parse_value(value, field, label):
    name, unit = label.name, label.unit
    if field.kind == 2:
        if type(value) is bool:
            return int(value)
        if isinstance(value, str) and value.lower() in ("true", "false"):
            return int(value.lower() == "true")
        raise ConfigurationError("invalid_value", f"{name} accepts true or false", parameter=name, requested=value)
    if type(value) is int:
        number = value
    elif isinstance(value, str) and len(value) <= 96:
        value = value.strip()
        if not unit and re.fullmatch(r"0x[0-9a-fA-F]+", value):
            number = int(value, 16)
        else:
            match = QUANTITY.fullmatch(value)
            scales = SCALES.get(unit, {None: 1})
            if match is None or match[2] not in scales:
                hint = "a value with units " + ", ".join(scales) if unit else "a dimensionless integer"
                raise ConfigurationError("invalid_unit", f"{name} requires {hint}",
                                         parameter=name, requested=value, unit=unit)
            exact = Fraction(match[1]) * scales[match[2]]
            if exact.denominator != 1:
                raise ConfigurationError("unsupported_precision", f"{name} must resolve to a whole {unit or 'number'}",
                                         parameter=name, requested=value, unit=unit)
            number = exact.numerator
    else:
        raise ConfigurationError("invalid_value", f"{name} needs a canonical integer or a quoted quantity",
                                 parameter=name, requested=value)
    bits = 8 * field.width
    minimum, maximum = (-(1 << 31), (1 << 31) - 1) if field.kind == 1 else (0, (1 << bits) - 1)
    if not minimum <= number <= maximum:
        raise ConfigurationError("numeric_overflow", f"{name} exceeds its {bits}-bit representation",
                                 parameter=name, requested=number, permitted=(minimum, maximum), unit=unit)
    raw = number & ((1 << bits) - 1)
    if not field.accepts(raw):
        raise ConfigurationError("out_of_range", f"{name} is outside the device's permitted values",
                                 parameter=name, requested=number, permitted=field.limits, unit=unit, step=field.step)
    return raw


def select_family(caps, name=None, base=None):
    if name is None:
        if base is not None:
            return base.family
        if len(caps.families) == 1:
            return next(iter(caps.families))
        raise ConfigurationError("missing_modulation", "Select a modulation family", permitted=family_names(caps))
    for family in caps.families:
        if name == family_name(family) or name == family:
            return family
    raise ConfigurationError("unsupported_modulation", f"Radio does not support {name!r}",
                             requested=name, permitted=family_names(caps))


def family_names(caps):
    return [family_name(family) for family in caps.families]


def schema_names(schema, scope, owner):
    return {describe(scope, owner, field).name: field for field in schema.values()}


def resolve_fields(schema, values, scope, owner, base=None):
    if not isinstance(values, Mapping):
        raise ConfigurationError("invalid_profile", "Parameters must be a name-to-value table")
    named = schema_names(schema, scope, owner)
    if unknown := values.keys() - named.keys():
        raise ConfigurationError("unsupported_parameter", "Unknown parameter: " + ", ".join(sorted(unknown)),
                                 parameters=sorted(unknown), permitted=list(named))
    result = dict(base or {})
    for name, field in named.items():
        if name in values:
            result[field.id] = parse_value(values[name], field, describe(scope, owner, field))
        elif field.id not in result and field.default is not None:
            result[field.id] = field.default
    # A change of parent resets an inherited inactive value to its defined sentinel.
    # Explicit incompatible values are reported by encode_fields.
    for name, field in named.items():
        if field.requires is not None and name not in values:
            if not field_active(schema, field, result):
                result[field.id] = field.default
    encode_fields(schema, result, scope, owner)
    return MappingProxyType(result)


def resolve_configuration(caps, values, name=None, base=None):
    family = select_family(caps, name, base)
    current = base.fields if base is not None and base.family == family else None
    config = Configuration(family, resolve_fields(caps.families[family], values, 0, family, current))
    caps.encode_configuration(config)
    return config


def named_configuration(caps, config):
    if config is None:
        return None
    fields = caps.family(config.family)
    return {"modulation": family_name(config.family),
            "parameters": {describe(0, config.family, field).name: field.logical(config.fields[key])
                           for key, field in fields.items()}}


def display_value(value, unit):
    if value is None:
        return "unavailable"
    if type(value) is bool:
        return "true" if value else "false"
    if unit == "Hz" and abs(value) >= 1000:
        unit, scale = next((label, factor) for label, factor in
                           (("GHz", 1000000000), ("MHz", 1000000), ("kHz", 1000)) if abs(value) >= factor)
        return f"{Decimal(value) / scale:f} {unit}"
    return f"{value} {unit}" if unit else str(value)


def parameter_rows(schema, scope, owner, current=None):
    rows = []
    for field in schema.values():
        label = describe(scope, owner, field)
        active = None if current is None else field_active(schema, field, current)
        dependency = None
        if field.requires is not None:
            parent, expected = field.requires
            other = schema[parent]
            dependency = {"parameter": describe(scope, owner, other).name, "equals": other.logical(expected)}
        rows.append({"name": label.name, "id": field.id, "purpose": label.purpose, "unit": label.unit,
                     "type": ("unsigned", "signed", "boolean")[field.kind], "read_only": field.read_only,
                     "wire_bits": field.width * 8,
                     "range": field.limits if field.ranged else None,
                     "values": (tuple(sorted(field.logical(value) for value in field.values if field.accepts(value)))
                                if not field.ranged else None), "step": field.step or None,
                     "default": field.logical(field.default) if field.default is not None else None,
                     "current": field.logical(current[field.id]) if current is not None and field.id in current else None,
                     "active": active, "requires": dependency, "vendor": str(field.vendor) if field.vendor else None})
    return rows
