# Migrate to experimental radioctl ABI 1.2

The 1.2 host works with existing ABI 1.0 and 1.1 firmware. Manufacturers can leave existing firmware, descriptors, widths and HELLO handling in place. ABI 1.2 is useful when a device needs direction-independent discovery, wider frequency words, or richer capability declarations. No physical device was accessed or flashed for this implementation.

## Device migration

1. Choose an accurate legacy view if one exists. Keep the original one-byte HELLO, descriptor and requests for that view. Advertise tag 16 on radio zero if a host can upgrade. Otherwise return UNSUPPORTED with the minimum-minor detail from the specification. Implement the explicit two-byte HELLO before exposing the 1.2 view.
2. Declare only operations the hardware performs. A TX-only radio declares TX and STATUS, plus configuration, readback and cancellation if applicable. A fixed-configuration radio can use a read-only schema and omit CONFIGURE. Continuous RX needs cancellation. Mixed device instances each describe their own directions and sharing.
3. Keep u32 Hz on inexpensive or lower-frequency hardware. Use tag 17 only for a family that requires a u64 Hz word. Treat its schema order as the contract for configuration, ACQUIRE and readback. Preserve separate physical and operational limits.
4. Publish named channel tables and bounded conditional rules for restrictions the host can explain. Publish per-operation packet lengths where they vary by format. Firmware must still enforce permitted channels, formats, current resource availability, and its usual hardware-disable and TX rules.
5. Advertise the confirmation views the device can provide. Describe temporary RX activation only where supported. A device that verifies only committed settings can say so without fabricating effective hardware readback.
6. Generate the immutable descriptor and constants offline. Independent endpoints can implement it with fixed structures and hardcoded checks. No on-device JSON, generic rule interpreter, dynamic allocation or additional arithmetic is required for the legacy view. [Normative encoding and limits](radioctl-abi-1.2.md)

Compile the example 1.2 declaration and optionally include the generated C header in firmware.

```bash
radioctl-compile-descriptor examples/abi12-channel-descriptor.json \
  --binary /tmp/radioctl12.bin --header /tmp/radioctl12.h --markdown /tmp/radioctl12.md
```

The declaration keeps schema 1 and adds `abi_minor: 2`, optional `upgrade_minor` for a legacy declaration, `wire_bits: 64` on a canonical frequency field, and optional `constraints`, `channel_plans`, `packet_formats` and `confirmation`. With a wide family, use field-level defaults. Exact integers are used in the declaration. The generated header includes ROM bytes, payload limits, wide frequency constants, channel mappings and per-format interface caps. [Example declaration](../examples/abi12-channel-descriptor.json)

## Host and device compatibility

The compatibility tests negotiated each view and exercised packet or configuration transactions. The older host columns were exercised by limiting the host to the older handshake and schema, with independent raw-wire devices implementing the fallback.

| Host | Device view offered | Tested result |
| --- | --- | --- |
| 1.0 | 1.0 | Legacy HELLO and u32 configuration, then continuous RX and cancellation |
| 1.1 | 1.0 | Legacy HELLO selected 1.0 and RX worked |
| 1.1 | 1.1 | 1.1 descriptor with vendor fields and RX worked |
| 1.2 | 1.0 | Unmodified one-byte HELLO and legacy operation bodies |
| 1.2 | 1.1 | Unmodified one-byte HELLO, unchanged descriptor, operations and readback |
| 1.2 | 1.2-only | Explicit refusal of legacy probe, extended HELLO and new capabilities |
| 1.2 | Dual-view 1.2 | Legacy discovery signalled an upgrade, which reloaded the 1.2 descriptor |
| 1.0 | Dual-view 1.2 with 1.0 view | Used the u32 field for RX at the safe lower frequency and rejected out-of-range values |
| 1.1 | Dual-view 1.2 with 1.1 view | Used the u32 field and did not enter the 1.2 view |
| 1.0 or 1.1 | TX-only or UWB 1.2-only | Explicit incompatibility before any configuration or radio operation |

## New fixtures and demonstrated limits

The 19 existing exotic models remain available. Ten new modes use a standard-library-only independent wire peer. It calculates wire responses from the specification and feeds the production decoder in fragments.

| Fixture | Demonstrated behaviour |
| --- | --- |
| `abi12-tx` | TX-only without dummy RX or CANCEL. Verified apply checks readback and sends no TX. An explicit TX request completes. |
| `abi12-mixed`, `abi12-fixed` | RX-only and TX-only interfaces can coexist. The fixed RX instance omits CONFIGURE. Shared ownership temporarily makes TX unavailable. |
| `abi12-uwb` | Exact 6.4896 and 7.9872 GHz settings, physical envelope, channel-to-frequency equality and verified effective readback. |
| `abi12-dual-v0`, `abi12-dual-v1` | Safe u32 legacy projections and one canonical frequency in the 1.2 view. Contradictory mirrors fail discovery. |
| `abi12-plans` | Non-contiguous channel-only plans, physical limits wider than manufacturer policy, mutually exclusive modes and overlapping channel/BW power constraints. |
| `abi12-formats` | 127- and 2,047-byte RX/TX limits with separate payload and physical sizes. The host and independent peer reject oversized requests. RX length is checked against the owned operation's format. |
| `abi12-commit-only`, `abi12-pending` | Explicit committed-only support fails verified apply before any write. An unavailable effective view after a commit is reported as unconfirmed, without triggering TX. |

Adversarial tests cover descriptor and effective-readback truncation, a contradictory projection, duplicate records and IDs, unknown predicates and required records, missing and self references, conflicting rules including a three-way intersection, oversized rule partitions, malformed channel and packet limits, bounded decoder mutations, and a dishonest upgrade reply. Existing tests still exercise serial fragmentation beyond 255 bytes, 40-bit clock wrap and three-radio resource arbitration. [Independent fixtures](../radioctl/sim/abi12_fixtures.py) · [ABI 1.2 tests](../tests/test_radioctl_abi12.py) · [Golden vectors](../tests/vectors/radioctl-1.2.json)

## Workflows and remaining limitations

Use `config explain` to see exact units, readback support, named plans and format limits. `config validate` and `--dry-run` inspect descriptors and state without applying configuration. Verified apply requires a device that supports effective readback. [CLI walkthrough](radioctl-cli.md#abi-12-channels-wide-frequencies-and-packet-formats)

ABI 1.2 still uses bounded whole wire messages. Logical multi-frame packet reassembly, continuous streaming, generic scheduler clock domains, regulatory inference, arbitrary Boolean or executable rules and automatic mixed-PHY networking remain outside this revision. The rule validator checks bounded conditions on the same field, checks complete defaults, and validates actual settings against all applicable rules. It does not prove arbitrary cross-field satisfiability or future runtime availability. Frequency error keeps its old signed 32-bit domain.

Physical validation remains open. Bring up independently implemented 1.2 hardware to verify negotiation after reset, actual hardware readback, transport interruption, timing, malformed-request rejection, hardware-disable behaviour and each applicable TX guard. Establish RF reception or transmission and regulatory compliance through separate controlled testing.
