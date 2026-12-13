# Experimental radioctl ABI 1.2 extensions

This document is normative for the optional ABI 1.2 records and the 1.2 minimum contract. The [base wire ABI](radioctl-abi.md), [descriptor format](radioctl-descriptors.md) and [identifier registry](radioctl-registry.md) still apply. All integers on the wire are little-endian. Framing, tokens, operation IDs, base metadata and legacy field encodings retain their meanings.

## Negotiation

Clients first send device-scoped HELLO with body `01` and no second byte. A device with a legacy contract replies normally, with selected minor 0 or 1, and serves only that contract's descriptors and operations. To advertise 1.2 as well, append descriptor tag 16 with body `02` on radio zero only. A newer client MAY follow discovery of that tag with HELLO body `01 02` before any radio operation or configuration. It reloads every descriptor in the new view.

A 1.2-only device MUST reject `01` with UNSUPPORTED and error detail tag 126, length 1, value 2. A 1.2 client can then send `01 02`. A client that cannot support minor 2 fails explicitly. A successful `01 02` reply uses the ordinary HELLO reply layout and selects exactly minor 2. When upgrading from a successful legacy HELLO, identity, radio count and firmware version must match. Tag 16 MUST be absent from the 1.2 descriptors. An unsupported major receives the usual UNSUPPORTED response. A client MUST NOT try a different HELLO after a truncated, timed-out or otherwise uncertain transaction.

The selected descriptor set is immutable within its negotiated view. An upgrade changes the view before operation ownership exists. A device MUST NOT allow a legacy client to start 1.2 operations or see truncated settings. Dual-mode firmware must independently enforce the whole legacy contract while it is selected. A radio can offer a narrower legacy frequency subset, provided every legacy setting and operation remains valid and authorised. Use 1.2-only negotiation if the legacy view would need fictitious RX or a misleading descriptor. Ordinary firmware can keep replying to `01` with its existing minor and omit tag 16.

An example 1.2-only exchange, with token 1 for the legacy probe, begins with `000101ff01` → `010101ff027e0102`. The client follows with `000201ff0102`. [Canonical binary vectors](../tests/vectors/radioctl-1.2.json)

## Minimum device and operation contracts

- Device infrastructure requires HELLO and DESCRIPTOR. Each advertised radio requires STATUS and at least one of RX, ACQUIRE or TX. RX and ACQUIRE are receive operations. TX may be the only radio operation. Advertise RX capacity only when a receive operation exists, and TX capacity only with TX.
- CONFIGURE is optional. A radio omitting it MUST advertise one family with an immutable configuration. Every field in that family is read-only with a default. An empty schema denotes a family without fields. The host can obtain that configuration from the descriptor. Descriptor values do not certify hardware readback.
- A radio advertising continuous RX MUST support CANCEL. Bounded ACQUIRE and TX MAY omit it. Each accepted asynchronous operation owns its token through a terminal completion and releases or safely bounds hardware activity on stream closure. Concurrent RX and TX may own separate tokens. Packet events cannot belong to TX.
- Fixed-body operations CONFIGURE, TX, CANCEL, STATUS, RSSI, READ_CONFIG and SLEEP have no descriptor argument fields. RX and ACQUIRE use their declared argument words. A configuration-dependent operation uses its committed or immutable configuration, or the configuration embedded in its ACQUIRE request. The host needs that context to enforce the selected policy and correlate packets.
- The device MUST report unsupported requests explicitly and enforce hardware availability, manufacturer constraints and pre-existing TX guards independently. Existing resource groups and STATUS metadata 18 describe temporarily unavailable operations. A static rule does not predict current resource availability. Configuration, negotiation, discovery, and temporary RX for verification MUST NOT transmit.

## Descriptor records

Tags 17–21 below are defined in the explicitly selected 1.2 view. A sender MUST keep them out of legacy views. Unknown optional records retain their ordinary skip semantics. Unknown required features and mandatory-tag records still require compatibility failure. A malformed known record fails discovery before any operation begins.

| Tag | Cardinality | Body |
| --- | --- | --- |
| 16 | Once, legacy radio zero only | Supported extended HELLO minor, currently `02` |
| 17 | Once per scope and family | Extended canonical frequency |
| 18 | Up to 32 per radio | Conditional configuration rule |
| 19 | Up to 16 per radio | Named channel plan |
| 20 | Up to 24 per radio | Directional packet format |
| 21 | Once | Configuration confirmation bits |

Every record still fits the one-byte TLV body length and the complete descriptor limit of 4,096 bytes. Named plans and formats use a length-prefixed ASCII label matching `[a-z][a-z0-9_-]{0,31}`. There is no recursion or executable code. Device firmware can store these records in ROM with separately enforced constants and lookup tables.

### Tag 17. Extended canonical frequency

Body layout is scope u8, family u8, position u8, count u8, flags u8, step u64 Hz, then values as u64 Hz words, then default u64 if flag 0 is set. The family also occurs in tag 2. Count zero gives an inclusive two-word interval. Counts 1–16 give distinct positive values. Flags are bit 0 default and bit 1 read-only. A read-only field needs a default. Step zero adds no extra step. Steps are relative to the lower bound or least enumerated value. All values and the default are exact integer Hz.

- Scope 0 inserts the canonical field ID 1 at the zero-based position in the ordered tag 2 schema, or replaces a mirror already at that position. The rest of the schema is unchanged. CONFIGURE, the configuration prefix in ACQUIRE and READ_CONFIG configuration bodies encode this slot as u64. Operation argument words, other configuration words and metadata keep their original widths. Frequency-error metadata remains signed 32-bit Hz.
- Scope 1 describes a physical frequency envelope in the tag 15 space. Use position, flags and step zero. This record can describe a family whose operational interface uses only channel numbers. A physical envelope does not expand the set of permitted operations.
- If tag 2 or tag 15 also includes field ID 1 in the relevant scope, it is a mirror. The mirror MUST match the exact u32 projection of the extended range or ordered list. For a range, clamp the upper bound to u32 maximum. A mirror must have the same step and read-only flag. Its default must match the extended default if representable, otherwise be absent. A mirror with an empty projection, dependencies, custom bounds, a different type or unit, or contradictory placement is invalid. The public model exposes only one frequency. The wide encoding takes precedence in 1.2.
- Legacy tag 10 retains its u32 encoding. For a wide frequency use tag 17's own default, step and read-only bits. Tag 10 may annotate a u32 mirror, including its u32 default and step. Tag 14 continues to be a block of u32 defaults and is disallowed for a wide family. Declare other defaults for that family with their individual tag 10 annotations. The original fixed TX record (tag 5) also remains u32. For wide families use operation-specific conditional limits and device policy.

For example, the wire configuration `20 09000000 000013dc01000000` is family 32, channel 9, 7,987,200,000 Hz. The host accepts `7.9872 GHz` exactly. U32 devices reject it as overflow. JSON profile quantities can be quoted with exact units. Exports quote large frequencies as Hz when they exceed the interoperable JSON integer limit of 2^53−1. [Frequency and channel vector](../tests/vectors/radioctl-1.2.json)

### Tag 18. Conditional rule

The header is family u8, operation u8, target field ID u8, guard count u8, allowed domain kind u8, entry count u8. The family uses its final merged schema. Operation 0 means every configuration and operation on that family. A nonzero operation must be advertised RX (4), ACQUIRE (5), or TX (6) and limits that operation only. Rules for operation 0 and matching operation-specific rules all apply.

After the header come 0–4 guards. Each consists of predicate code u8 (1 means equals), referenced field ID u8 and its canonical raw word, of 4 or 8 bytes as declared. Each field may appear once in the guard and cannot be the target. Guards are conjoined. Zero guards makes the rule unconditional. There are no nested predicates or cross-family references. The radio's ordinary field validity, read-only and dependency rules still apply.

The permitted values then follow, of the target field's canonical width and signed interpretation where applicable:

| Kind | Encoding |
| --- | --- |
| 0 | Entry count 1, inclusive low and high words |
| 1 | Entry count 1–16, one word per distinct allowed value |
| 2 | Entry count 1–16, inclusive low and high for each range |

Values and range endpoints must be valid in the target field. Lists or ranges must be strictly increasing in logical numeric order and ranges may not overlap. Matching restrictions intersect. At discovery the host rejects duplicate rules and an empty intersection for any combination of applicable guards on the same target and operation. For each family, target and operation, partition the guard fields into their explicitly mentioned values and one “other” class when more allowed values exist. The Cartesian product must not exceed 256 cases. This check is conservative across different target fields. It does not solve a general satisfiability problem involving hardware state, packet data and every selector. Applications validate concrete settings and report that success as descriptor validation until the device confirms.

### Tag 19. Named channel plan

Body is family u8, plan selector u32, length-prefixed plan name, channel count u8, then 1–16 pairs of channel u32 and centre frequency u64 Hz. A plan must reference unsigned channel field 23. Optional unsigned field 24 selects a plan. Field 24 is enumerated. There must be one uniquely named plan per selectable value in that family. When field 24 is absent, the family has one plan with selector zero. Read-only selectors admit only their fixed value. Channel and plan fields cannot have parent dependencies.

Channel IDs within a plan are unique and can be non-contiguous. A channel must pass field 23's constraints. A mapped frequency must be positive and fit any announced operational frequency field and physical frequency envelope. When canonical frequency is present in the selected configuration, it MUST equal the plan entry for the selected channel. The host does not substitute a stale frequency or automatically switch plans. A channel-only device represents tuning using field 23 and omits field 1. The mapping remains discoverable. These are manufacturer operating declarations. They do not establish regulatory certification.

### Tag 20. Directional packet format

Body is family u8, operation u8, format selector field ID u8, selector value u32, application payload maximum u16, radioctl interface maximum u16, physical frame maximum u16, generated-byte count u8, stripped-byte count u8, then the length-prefixed format name.

An operation must be advertised RX, ACQUIRE or TX. With selector field ID zero, use selector value zero and one unconditional format for that family and operation. Otherwise the field is an unsigned discrete field (standard ID 25 is available). Supply exactly one uniquely named entry per selectable value. A family and operation have one selector field. There is no silent fallback for a missing format in a declared table. For family and operation pairs without a table, use the direction maximum in tag 1.

The interface maximum includes the bytes supplied to TX or delivered in a PACKET event, before serial framing. It is nonzero and cannot exceed the global TX/RX maximum for that direction. Zero application-payload or physical-frame maximum means undisclosed. If known, application payload maximum is at most the interface maximum. A known physical maximum must accommodate the interface maximum plus known directional framing overhead. Generated bytes are TX-only and stripped bytes RX/ACQUIRE-only. The inactive direction's count is zero. For the active direction, 255 means unknown. This record describes layer boundaries. It does not instruct the host to generate, strip or parse those bytes.

Host and device independently enforce interface lengths against the selected format. The host checks TX before I/O and checks a PACKET's declared length in the operation context before slicing out its payload. The bounded serial decoder can assemble a single frame across transport reads. Maximum wire body stays 4,096 bytes, maximum RX interface limit stays 3,838 and maximum packet metadata stays 255 bytes. There is no logical multi-frame reassembly facility in ABI 1.2.

### Tag 21. Confirmation bits

The one-byte record is valid with READ_CONFIG only. Bit 0 advertises committed readback and bit 1 advertises effective hardware readback. Bit 2 announces that a temporary RX operation may be needed to make configuration effective. Allowed values are 1, 3 and 7. Value 7 requires RX and CANCEL. With READ_CONFIG and no record, 1.2 assumes both views and no implicit activation step. Without READ_CONFIG there is no readback. Unsupported views should return UNSUPPORTED. An advertised view can currently be absent, encoded as `00`, for example when hardware has not applied the settings.

Configuration explanation distinguishes descriptor defaults, committed settings and effective settings. Verified apply requires effective readback support. It verifies the commit and reads effective settings, or uses explicitly allowed temporary RX and then cancels it. An immutable radio verifies its existing effective state without issuing CONFIGURE. A committed-only declaration causes verified apply to decline before writing. If an effective view is advertised but remains absent after a commit and RX verification is unavailable, apply reports an unconfirmed commit. In particular, the host never uses TX to activate configuration for verification. There is no implicit unverified apply. The public CONFIGURE method still explicitly commits a configuration and returns its identifier.

## Optional TX airtime policy extension

Descriptor tag 22 and radio-scoped operation 12 (`TX_POLICY`) form a single optional extension. Either negotiated descriptor view may advertise both. A client with no knowledge of the extension can still discover and receive using the base ABI. TX authorization and accounting apply in both views. Re-negotiation and stream closure have no effect on policy state. The existing fixed TX configuration, TX payload cap, TX power and matching-RX requirement still apply. An airtime descriptor requires a TX-capable radio and a zero legacy quiet interval in tag 6. Zero in that field grants no transmission rights.

Tag 22 occurs at most once per radio. Its body contains low and high sub-band edges in Hz (u32 each), duty cycle in parts per thousand (u16), observation window and reboot quarantine in ms (u32 each), accounting unit in ms (u8), peak reservation as a count of accounting units (u16), followed by the ASCII policy name to the end of the record. Names match `[a-z][a-z0-9_-]{0,31}`. This is a sub-band declaration and does not expand the device's TX configuration. `TX_POLICY` declares an empty argument schema and uses fixed request bodies.

| Request body | Action |
| --- | --- |
| One u8 payload length | Query availability and nominal charge for this size. Zero and sizes above the TX interface limit are invalid. |
| `01 4c 52` | Explicitly arm the gate until hardware reboot. Arming does not cancel quarantine or clear a timing fault. |

After an OK code the reply contains flags (u8, bits 0 armed, 1 reboot quarantine, 2 timing fault), used charge in accounting units (u16), conservative retry in device ms (u32), and nominal rounded packet charge in accounting units (u8, zero for an arm reply). The raw reply after its status is eight bytes. During quarantine or timing fault, the host reports no available airtime. The firmware may wait for additional bucket expiries after the retry delay. A zero delay makes the operation eligible for further checks and does not reserve airtime or guarantee admission.

For a deferred TX request, WAIT with error detail TLV tag 4 (u32 device retry ms) identifies rejection **before** RF startup. Generic clients may wait and retry a known deferral. An accepted TX owns its usual token through a terminal event. A transport timeout or failed completion is an uncertain attempt, and the extension authorizes no automatic resend. POLICY continues to indicate a blocked gate, incompatible effective PHY or other device restriction. A local arm is an operator action. The marker has no user-authentication semantics and simply distinguishes deliberate arming from a query.
