# radioctl identifier registry

This registry is part of the experimental 1.x ABI. Assignments are
append-only within a major. Conventional terms describe radio functions
and units across implementations. Chipset register maps have no role in
generic configuration. Vendor owners manage UUID-scoped identifiers.

## Modulation and parameters

Standard family 1 is LoRa and 2 is FSK. Zero is reserved. 3–127 are
reserved for standard assignments. Families 128–239 are unallocated
experimental aliases and MUST NOT be treated as portable registered
families until a namespace mapping is standardised. 240–255 are
reserved. A parameter name appears in its owning scope.

| Scope | ID | Portable name | Unit |
| --- | ---: | --- | --- |
| Any PHY | 1 | frequency | Hz |
| Any PHY | 22 | tx-power | dBm |
| Any PHY (1.2) | 23 | channel | unsigned channel identifier |
| Any PHY (1.2) | 24 | channel-plan | unsigned plan selector |
| Any PHY (1.2) | 25 | packet-format | unsigned format selector |
| LoRa | 2 | bandwidth | Hz |
| LoRa | 3 | spreading-factor | integer |
| LoRa | 4 | coding-rate-denominator | integer N in 4/N |
| LoRa | 5 | sync-word | logical byte |
| LoRa | 6 | preamble | symbols |
| FSK | 20 | bit-rate | bit/s |
| FSK | 21 | deviation | Hz |
| ACQUIRE | 1 | acquisition-window | ms |
| ACQUIRE | 2 | cad-symbols | symbols |
| ACQUIRE | 3 | cad-peak | device-declared threshold units |
| ACQUIRE | 4 | cad-minimum | device-declared threshold units |

Unknown standard-numbered parameters are shown as `parameter-N` pending
registry support. Parameter 0 and 240–255 are reserved. 128–239 are
negotiated vendor aliases for keys qualified by UUID. The annotation unit
registry is 0 dimensionless, 1 Hz, 2 dBm, 3 ms, 4 symbols, 5 bit/s,
6 µs (wire annotation spelling `us`), 7 ppm, 255 registry default.
Unassigned unit IDs must use a future compatible annotation definition.

## Operations, events and outcomes

Operations 1–11 are defined by the [wire ABI](radioctl-abi.md). Operation 12 is
the optional [TX airtime policy extension](radioctl-abi-1.2.md#optional-tx-airtime-policy-extension).
Events 1 packet, 2 observation and 3 completion are defined. Zero
is reserved in both registries. IDs 13–127 for operations and 4–127 for
events are available for future standard assignments. Operations
128–239 require a vendor mapping. IDs 240–255 stay reserved.
Device-specific event payloads SHOULD use a documented namespace in
their extension body when exposed to outside clients. Generic hosts
preserve unknown event bodies without interpreting them. Event namespace
registration does not confer operation support.

| Observation flag | Value |
| --- | --- |
| Frame completion | 0x002 |
| Preamble | 0x004 |
| Valid header | 0x010 |
| Invalid header | 0x020 |
| CRC failure | 0x040 |
| CAD done | 0x080 |
| Activity | 0x100 |
| Hardware timer expired | 0x200 |

Completion outcomes: 0 quiet, 1 received frame, 2 acquisition expiry,
3 invalid header, 4 CRC failure, 5 hardware timeout, 6 fault,
7 disabled, 8 cancelled, 9 dropped packet, 10 TX sent. 11–255 are
unassigned. A host preserves an unknown outcome without treating it as
success.

## Metadata

| ID | Type and unit | Meaning |
| --- | --- | --- |
| 1 | u32 µs, wrapping | Device observation tick, domain documented by device |
| 2 | i16 half-dBm | Packet or instantaneous RSSI |
| 3 | i8 quarter-dB | SNR |
| 4 | i32 Hz | Frequency error |
| 5 | u8 | Configuration identifier |
| 6 | bool u8 | CRC accepted |
| 7 | bool u8 | Device hardware enable pin level |
| 8 | u16 | Device-specific errors |
| 9 | u8 | Device-specific fault detail |
| 10 | u16, wrapping | Device recoveries |
| 11 | i16 half-dBm | Signal RSSI |
| 12–15 | u32 µs each | Profile switch, CAD, RX-ready, occupied time |
| 16 | u16, wrapping | Device packet drops |
| 17 | u16, wrapping | Additional IRQ observations coalesced before delivery |
| 18 | sequence of u8 | Currently unavailable operation codes |

Zero is reserved. IDs 19–127 await standard assignment. Unknown metadata
remain opaque bytes. Hardware-specific errors remain useful as context
for a human-readable fault report. Consult the device's documentation
for the enable input's polarity, timestamp domain and coalescing behavior.

## Errors

| Code | Result |
| --- | --- |
| 0 | OK |
| 1 | Invalid request |
| 2 | Unsupported operation or unsupported HELLO major |
| 3 | Busy |
| 4 | Hardware disabled |
| 5 | Manufacturer policy |
| 6 | Enforced TX quiet interval or airtime deferral |
| 7 | Device fault |
| 8 | Invalid state |
| 9 | Unsupported parameter |
| 10 | Out-of-range parameter |
| 11 | Invalid combination |
| 12 | Shared resource conflict |

Codes 13–255 are unassigned. Local host policy, timeouts, framing failures,
and ABI incompatibilities have separate host error categories and are
never represented as a successful device result.
