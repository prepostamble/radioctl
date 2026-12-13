# Capability descriptors and configuration schema

This document defines the base descriptor records used by experimental
ABI 1.1 and 1.2. See the [1.2 record definitions](radioctl-abi-1.2.md#descriptor-records)
for optional extensions and the additional direction-specific checks.
Descriptors are immutable byte strings. They MAY be generated offline
and stored in ROM. A device does not need a descriptor interpreter, JSON,
dynamic memory or descriptive strings for standard parameters. The
firmware still validates each request against independently enforced
hardware and manufacturer restrictions.

## Records

Each record consists of tag u8, body size u8, and its body. Tag zero
is reserved. Records may occur in any order. Tags 2, 3, 10, 13, 14
and 15 may repeat for distinct subjects. Other defined tags occur at most
once. Unknown tags 1–191 are optional and skipped. Unknown tags 192–255
require an explicit compatibility failure in 1.1 and later. A malformed
recognized record MUST fail the descriptor.

| Tag | Body |
| --- | --- |
| 1 | Max RX u16, max TX u16, nonempty printable UTF-8 radio name |
| 2 | Modulation family ID u8, followed by field entries in wire order |
| 3 | Operation ID u8, followed by argument field entries in wire order |
| 4 | Metadata IDs as u8 octets |
| 5 | Manufacturer-required TX configuration in CONFIGURE format |
| 6 | Manufacturer TX quiet interval u32 ms, maximum TX power i16 dBm |
| 7 | Supported observation flag mask u16 |
| 8 | Byte 1 means TX requires an active RX operation |
| 9 | Required feature IDs as u8 octets. See the compatibility policy |
| 10 | Parameter annotation, defined below |
| 11 | Shared resource group u8, nonzero, device-scoped |
| 12 | Largest accepted request body u16, 1–4096. Default 4096 |
| 13 | Vendor namespace UUID in 16 octets, extension ID u16, opaque bytes |
| 14 | Explicit family defaults in CONFIGURE format, one record per family |
| 15 | Descriptive hardware family ID u8, followed by descriptive field entries |

Tags 1, 2 and 3 are mandatory. The operation list contains per-radio
operations. Device-level negotiation operations are implicit. TX support
and a nonzero max TX MUST agree. A descriptor MAY disclose a descriptive
hardware envelope in tag 15 separately from the permitted configurations
of tag 2. The host MUST use tag 2 to validate requests and tag 5–8 for
additional operations restrictions. The descriptive envelope MUST contain
the corresponding permitted wire values where both are declared. A missing
envelope means the device did not disclose distinct physical limits.
STATUS reports current availability without changing the static records.

Field entries consist of field ID u8, value count u8, and raw u32 words.
With count zero, two words declare an inclusive unsigned raw interval
`minimum, maximum`. Otherwise the count is the number of distinct
words in a discrete set. The field's location in the record determines
its word position in the request. Field and owner IDs are scoped. A
given field ID MUST appear once in a schema. In ABI 1.1, vendor field IDs
128–239 MUST have a tag 10 namespace annotation.

## Parameter annotation, tag 10

| Offset | Member |
| --- | --- |
| 0 | Scope u8, 0 family or 1 operation |
| 1 | Owner u8, modulation family or operation code |
| 2 | Field ID u8 within the selected schema |
| 3 | Type u8, 0 unsigned, 1 signed two's complement, 2 boolean |
| 4 | Optional-member flags u8 |
| 5 | Unit ID u8, 255 to use the registry |
| 6 | Step u32 in canonical units, 0 for no extra step |

Optional members follow in ascending flag order:

| Flag | Member |
| --- | --- |
| 0x01 | Default u32, encoded like a requested value |
| 0x02 | Read-only, zero extra bytes. The default records the fixed value |
| 0x04 | Dependency parent ID u8 then required raw value u32 |
| 0x08 | Inclusive semantic minimum and maximum u32 in the declared type |
| 0x10 | Vendor namespace UUID, 16 bytes, key length u8, ASCII key, then UTF-8 purpose |

Validate both the base raw range/list and the typed interpretation.
A signed range MUST declare semantic bounds. A signed range spanning
zero uses a base raw interval broad enough to cover its two's complement
values. Boolean wire values are 0 and 1. Steps are relative to the lower
semantic bound or the smallest declared typed value. A dependent field
is active only if its parent is active and equals the declared word. An
inactive slot remains present as its default sentinel. A dependency graph
MUST be acyclic and reference accepted parent values. A read-only or
dependent field MUST have a default. Both annotation and tag 14 may
declare defaults in a descriptor, but a field MUST have at most one
default declaration.

Standard IDs get names, units and purpose from the
[identifier registry](radioctl-registry.md). A vendor key is a lowercase
ASCII letter followed by at most 31 lowercase letters, digits or hyphens.
The declared key length MUST fit within the annotation record.
Its portable name is `x-<UUID without hyphens>.<key>`. Namespace and name
are part of the portable identity, while the numeric alias can vary per
device. Host CLI range errors use the discovered constraints. A vendor
operation can be invoked through its negotiated alias and field schema.

## Vendor extension payloads, tag 13

UUIDs use the 16 RFC 9562 octets in network order. A vendor SHOULD select
a persistent UUIDv4 or UUIDv7 namespace and allocate stable local IDs in
it. Local extension record zero maps device code u8 to local operation
ID u16 as repeated three-byte entries. Device codes 128–239 require this
mapping when declared as operations. The host address for a mapped
operation is `x-<UUID without hyphens>.operation-<local ID>`. Descriptor
record IDs above zero are opaque extension advertisements. Clients can
require them by UUID and local ID. The UUID is an identifier. Device
identity and firmware policy require independent trust. [RFC 9562](https://www.rfc-editor.org/rfc/rfc9562.html)

## Compilation

```sh
radioctl-compile-descriptor examples/minimal-radio.json \
  --binary /tmp/example.bin --header /tmp/example.h --markdown /tmp/example.md
```

The declaration fields correspond to the tables above. Family and field
IDs are numeric, and operation/metadata names can use the standard
registry spellings. The resulting C header contains ROM bytes, their
length, packet limits, request limits and constants for ranges. Override
the generated ROM qualifier macro for the target's address space.
Firmware is free to use different internal storage. The generated bytes
define the public descriptor. The hardware implementation independently
validates requests and enforces its constraints.
