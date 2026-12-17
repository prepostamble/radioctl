"""Emit ROM tables and compile-time gates from a validated one-radio descriptor."""
from radioctl.abi import EventCode, Kind, Metadata, Op, Outcome, Reply, State
from radioctl.capabilities import read_descriptor
from radioctl.extensions12 import HELLO_MINOR_DETAIL, UPGRADE


def schema_definitions(caps):
    """Compile ordered schema offsets, widths and limits. No runtime interpreter."""
    for prefix, schemas in (("PHY", caps.families), ("ARGS", caps.operations)):
        for owner, schema in schemas.items():
            key = f"CTL_{prefix}_{int(owner)}"
            offset = int(prefix == "PHY")
            for field in schema.values():
                name = f"{key}_{field.id}"
                yield f"#define {name}_OFFSET {offset}"
                yield f"#define {name}_WIDTH {field.width}"
                suffix = "ULL" if field.width == 8 else "UL"
                if field.ranged:
                    yield f"#define {name}_MIN {field.values[0]}{suffix}"
                    yield f"#define {name}_MAX {field.values[1]}{suffix}"
                else:
                    values = ", ".join(f"{value}{suffix}" for value in field.values)
                    yield f"#define {name}_VALUES {values}"
                offset += field.width
            yield f"#define {key}_SIZE {offset}"
    for key in Metadata:
        yield f"#define CTL_SUPPORTS_{key.name} {int(key in caps.metadata)}"


def emit(path, data, identity, version, *, minor=1, extra=(), upgrade=None):
    caps = read_descriptor(data, minor=minor)
    if not identity or not identity.isascii() or not identity.isprintable() or any(c in identity for c in '"\\'):
        raise ValueError("Expected a printable, unescaped identity")
    if minor not in (1, 2) or caps.max_tx > caps.max_request:
        raise ValueError("Unsupported ABI or TX larger than request buffer")
    supported = {Op.CONFIGURE, Op.RX, Op.ACQUIRE, Op.CANCEL, Op.STATUS, Op.READ_CONFIG,
                 Op.TX, Op.TX_POLICY, Op.RSSI}
    if set(caps.operations) - supported:
        raise ValueError("No core handler for advertised operation")
    if caps.max_request < (3 if caps.tx_airtime else 2) or (caps.tx_airtime and caps.max_tx > 255):
        raise ValueError("Incompatible request or airtime-policy width")
    if any(sum(field.width for field in arguments.values()) > caps.max_request
           for arguments in caps.operations.values()):
        raise ValueError("Operation arguments exceed request buffer")
    if caps.observations and not caps.max_rx:
        raise ValueError("Observation events require a receive operation")
    if upgrade is not None and not caps.upgrade_minor:
        raise ValueError("Missing upgrade advertisement")
    if caps.upgrade_minor:
        trailer = bytes((UPGRADE, 1, 2))
        if not data.endswith(trailer):
            raise ValueError("Upgrade must be the last record")
        prefix = data[:-len(trailer)]
        if upgrade is None or not upgrade.startswith(prefix) or len(upgrade) != len(data):
            raise ValueError("Dual views require a common prefix and equal-length final records")
        modern = read_descriptor(upgrade, minor=2)
        if modern.readback != caps.readback:
            raise ValueError("Both views must expose the same readback contract")
        # Store only the changed final record. Both offsets remain byte-addressable.
        data += upgrade[len(prefix):]
    readback_size = max(8 + sum(field.width for field in schema.values())
                        for schema in caps.families.values()) if caps.readback else 0
    definitions = [
        "/* Generated from the radioctl ABI and target descriptor. */",
        "#ifndef CONTROLLER_RADIOCTL_ABI_H", "#define CONTROLLER_RADIOCTL_ABI_H",
        "#define CTL_ABI_MAJOR 1", f"#define CTL_ABI_MINOR {minor}",
        f"#define CTL_HELLO_MINOR_DETAIL {HELLO_MINOR_DETAIL}",
        f"#define CTL_FW_MAJOR {version[0]}", f"#define CTL_FW_MINOR {version[1]}",
        f'#define CTL_IDENTITY "{identity}"', f"#define CTL_MAX_REQUEST {caps.max_request}",
        f"#define CTL_RESOURCE_GROUP {caps.resource_group or 0}",
        f"#define CTL_MAX_RX {caps.max_rx}", f"#define CTL_MAX_TX {caps.max_tx}",
        f"#define CTL_TX_REQUIRES_RX {int(caps.tx_requires_rx)}",
        f"#define CTL_READBACK_SIZE {readback_size}", f"#define CTL_READBACK {caps.readback}",
        f"#define CTL_HAS_OBSERVATIONS {int(bool(caps.observations))}",
        f"#define CTL_UPGRADE_BYTES {3 if caps.upgrade_minor else 0}", *extra,
    ]
    definitions.extend(schema_definitions(caps))
    for op in sorted(supported):
        definitions.append(f"#define CTL_HAS_{op.name} {int(op in caps.operations)}")
    for prefix, enum in (("", Kind), ("", Op), ("REPLY_", Reply), ("EVENT_", EventCode),
                         ("META_", Metadata), ("STATE_", State)):
        definitions.extend(f"#define CTL_{prefix}{item.name} {item.value}" for item in enum)
    for item in Outcome:
        name = {"FAULT": "FAILED", "RADIO_TIMEOUT": "TIMEOUT"}.get(item.name, item.name)
        definitions.append(f"#define CTL_{name} {item.value}")
    definitions += ["#define CTL_PENDING 255", "#ifdef RADIOCTL_DESCRIPTOR",
                    "static const FW_ROM uint8_t descriptor[] = {"]
    definitions.extend("    " + ", ".join(f"0x{byte:02x}" for byte in data[i:i + 12]) + ","
                       for i in range(0, len(data), 12))
    definitions.extend(["};", "#endif", "#endif"])
    path.write_text("\n".join(definitions) + "\n")
