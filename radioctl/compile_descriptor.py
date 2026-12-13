#!/usr/bin/env python3
"""Compile a device declaration into a validated radioctl ROM descriptor."""

import argparse
import json
from pathlib import Path
from uuid import UUID
import re
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from radioctl.abi import Metadata, Op  # noqa: E402
from radioctl.capabilities import Configuration, Field, make_descriptor, read_descriptor  # noqa: E402
from radioctl.configuration import named_configuration, parameter_rows  # noqa: E402
from radioctl.extensions12 import ChannelPlan, Constraint, PacketFormat, policy_rows  # noqa: E402
from radioctl.profiles import MAX_PROFILE, reject_noninteger, unique_table  # noqa: E402
from radioctl.registry import family_name, operation_name  # noqa: E402


def code(value, enum):
    if type(value) is int or (isinstance(value, str) and value.isascii() and value.isdigit()):
        return int(value)
    return enum[value.replace("-", "_").upper()].value


def word(value):
    if type(value) is not int or not -(1 << 31) <= value <= 0xffffffff:
        raise ValueError("Descriptor values must fit in a 32-bit word")
    return value & 0xffffffff


def field(item):
    known = {"id", "range", "values", "type", "unit", "step", "default", "read_only",
             "requires", "semantic_bounds", "vendor", "name", "purpose", "wire_bits"}
    if item.keys() - known or ("range" in item) == ("values" in item):
        raise ValueError("A field needs exactly one range or values declaration and known options")
    kind = {"unsigned": 0, "signed": 1, "boolean": 2}[item.get("type", "unsigned")]
    bounds = item.get("semantic_bounds")
    depends = item.get("requires")
    bits = item.get("wire_bits", 32)
    if type(bits) is not int or bits not in (32, 64):
        raise ValueError("Field width must be 32 or 64 bits")

    def canonical(value):
        if bits == 32:
            return word(value)
        if type(value) is not int or not 0 <= value < 1 << 64:
            raise ValueError("Extended frequency must fit unsigned 64-bit Hz")
        return value

    return Field(id=item["id"], values=tuple(map(canonical, item.get("range", item.get("values")))),
                 ranged="range" in item, kind=kind, unit=item.get("unit"), step=item.get("step", 0),
                 default=canonical(item["default"]) if "default" in item else None, read_only=item.get("read_only", False),
                 requires=(depends[0], word(depends[1])) if depends else None,
                 bounds=tuple(map(word, bounds)) if bounds else None,
                 vendor=UUID(item["vendor"]) if "vendor" in item else None,
                 key=item.get("name"), help=item.get("purpose", ""), width=bits // 8)


def config(entry):
    return Configuration(int(entry["family"]), {int(key): word(value) for key, value in entry["fields"].items()})


def compile_descriptor(doc):
    keys = {"schema", "name", "max_rx", "max_tx", "families", "operations", "metadata", "observations",
            "tx_fixed", "tx_limits", "tx_requires_rx", "defaults", "resource_group", "max_request",
            "required_features", "extensions", "physical_families", "abi_minor", "upgrade_minor",
            "constraints", "channel_plans", "packet_formats", "confirmation"}
    if not isinstance(doc, dict) or type(doc.get("schema")) is not int or doc["schema"] != 1 or doc.keys() - keys:
        raise ValueError("Expected a schema 1 device declaration")
    families = {int(family): tuple(map(field, settings)) for family, settings in doc["families"].items()}
    operations = {code(op, Op): tuple(map(field, settings)) for op, settings in doc["operations"].items()}
    if len(families) != len(doc["families"]) or len(operations) != len(doc["operations"]):
        raise ValueError("Duplicate normalized radio or operation identifier")
    minor = doc.get("abi_minor", 1)
    if type(minor) is not int or minor not in (0, 1, 2):
        raise ValueError("Unsupported ABI minor")
    constraints = tuple(Constraint(entry["family"], code(entry.get("operation", 0), Op), entry["field"],
                                   tuple(map(tuple, entry.get("when", ()))), tuple(map(tuple, entry["ranges"])))
                        for entry in doc.get("constraints", ()))
    plans = tuple(ChannelPlan(entry["family"], entry.get("selector", 0), entry["name"],
                              tuple(map(tuple, entry["channels"]))) for entry in doc.get("channel_plans", ()))
    formats = tuple(PacketFormat(entry["family"], code(entry["operation"], Op), entry.get("field", 0),
                                 entry.get("selector", 0), entry.get("payload_max", 0), entry["interface_max"],
                                 entry.get("frame_max", 0), entry.get("generated", 0), entry.get("stripped", 0),
                                 entry["name"]) for entry in doc.get("packet_formats", ()))
    data = make_descriptor(doc["name"], doc["max_rx"], doc["max_tx"], families, operations,
                           [code(key, Metadata) for key in doc.get("metadata", [])],
                           doc.get("observations", 0), config(doc["tx_fixed"]) if "tx_fixed" in doc else None,
                           tuple(doc["tx_limits"]) if "tx_limits" in doc else None,
                           doc.get("tx_requires_rx", False), defaults=tuple(map(config, doc.get("defaults", []))),
                           resource_group=doc.get("resource_group"), max_request=doc.get("max_request"),
                           required=doc.get("required_features", ()),
                           physical_families={int(family): tuple(map(field, settings))
                                              for family, settings in doc.get("physical_families", {}).items()},
                           extensions=tuple((UUID(entry["vendor"]), entry["id"], bytes.fromhex(entry["data"]))
                                            for entry in doc.get("extensions", [])), minor=minor,
                           upgrade_minor=doc.get("upgrade_minor"), constraints=constraints, channel_plans=plans,
                           packet_formats=formats, confirmation=doc.get("confirmation"))
    return data, read_descriptor(data, minor=minor)


def c_header(data, caps, symbol):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", symbol):
        raise ValueError("Invalid C symbol")
    prefix = symbol.upper()
    lines = [f"#ifndef {prefix}_H", f"#define {prefix}_H", "#include <stdint.h>", "",
             f"#ifndef {prefix}_ROM", f"#define {prefix}_ROM const", "#endif",
             f"#define {prefix}_SIZE {len(data)}", f"#define {prefix}_MAX_RX {caps.max_rx}",
             f"#define {prefix}_MAX_TX {caps.max_tx}", f"#define {prefix}_MAX_REQUEST {caps.max_request}"]
    for group_name, groups in (("PHY", caps.families), ("OP", caps.operations)):
        for owner, fields in groups.items():
            for key, parameter in fields.items():
                if parameter.ranged:
                    name = f"{prefix}_{group_name}_{owner}_{key}"
                    lo, hi = parameter.limits
                    if parameter.width == 8:
                        lines += [f"#define {name}_MIN UINT64_C({lo})", f"#define {name}_MAX UINT64_C({hi})"]
                    else:
                        lines += [f"#define {name}_MIN ({lo}L)",
                                  f"#define {name}_MAX ({hi}{'UL' if hi > 2147483647 else 'L'})"]
                elif parameter.width == 8:
                    name = f"{prefix}_{group_name}_{owner}_{key}"
                    lines += [f"#define {name}_VALUE_{index} UINT64_C({value})"
                              for index, value in enumerate(parameter.values)]
    for plan in caps.channel_plans:
        for channel, hz in plan.channels:
            suffix = f"UINT64_C({hz})" if hz > 0xffffffff else f"{hz}UL"
            lines.append(f"#define {prefix}_CHANNEL_{plan.family}_{plan.selector}_{channel}_HZ {suffix}")
    for fmt in caps.packet_formats:
        lines.append(f"#define {prefix}_FORMAT_{fmt.family}_{fmt.operation}_{fmt.selector}_MAX {fmt.interface_max}U")
    lines.append(f"static {prefix}_ROM uint8_t {symbol}[{prefix}_SIZE] = {{")
    lines += ["    " + ", ".join(f"0x{value:02x}" for value in data[i:i + 12]) + "," for i in range(0, len(data), 12)]
    return "\n".join(lines + ["};", "#endif", ""])


def markdown(caps):
    lines = [f"# {caps.name}", "", f"RX limit {caps.max_rx} bytes. TX limit {caps.max_tx} bytes.", ""]
    for scope, groups, naming in ((0, caps.families, family_name), (1, caps.operations, operation_name)):
        for owner, fields in groups.items():
            lines.extend([f"## {naming(owner)}", ""])
            for row in parameter_rows(fields, scope, owner):
                constraint = row["range"] if row["range"] is not None else row["values"]
                lines.append(f"- `{row['name']}` in {row['unit'] or 'canonical units'}, "
                             f"allowed {constraint}, default {row['default']}. {row['purpose']}")
            lines.append("")
    if caps.tx_fixed is not None:
        lines.append(f"Manufacturer TX configuration `{named_configuration(caps, caps.tx_fixed)}`")
    for label, rows in policy_rows(caps).items():
        if rows:
            lines.extend(("", f"## {label.replace('_', ' ').title()}", ""))
            lines.extend(f"- `{json.dumps(row)}`" for row in rows)
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("declaration", type=Path)
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--header", type=Path)
    parser.add_argument("--markdown", type=Path)
    parser.add_argument("--symbol", default="radioctl_descriptor")
    args = parser.parse_args()
    try:
        with args.declaration.open("rb") as source:
            raw = source.read(MAX_PROFILE + 1)
        if len(raw) > MAX_PROFILE:
            raise ValueError("Declaration exceeds 64 KiB")
        data, caps = compile_descriptor(json.loads(raw, object_pairs_hook=unique_table,
                                                   parse_float=reject_noninteger, parse_constant=reject_noninteger))
        header = c_header(data, caps, args.symbol) if args.header else None
        if args.binary:
            args.binary.write_bytes(data)
        if args.header:
            args.header.write_text(header, encoding="utf-8")
        if args.markdown:
            args.markdown.write_text(markdown(caps), encoding="utf-8")
    except (OSError, ValueError, KeyError, AttributeError, TypeError, IndexError, OverflowError, struct.error) as error:
        parser.exit(1, f"radioctl descriptor: {error}\n")
    print(f"{caps.name}: {len(data)} bytes, {len(caps.families)} modulation(s), {len(caps.operations)} operation(s)")


if __name__ == "__main__":
    main()
