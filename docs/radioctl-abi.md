# radioctl wire ABI 1.x

**Status: experimental.** This document describes the base wire protocol for ABI 1.x.
Version 1.1 adds optional capability and readback records without changing
existing frame layouts. [ABI 1.2](radioctl-abi-1.2.md) adds explicit
minor negotiation, direction-independent discovery and optional descriptor
records. The [portability audit](radioctl-exotic-phy.md) covers independent
virtual implementations. This document uses MUST, SHOULD and MAY as
requirements. Examples are informative.

[Capability descriptors](radioctl-descriptors.md) · [Identifier registry](radioctl-registry.md) ·
[Compatibility policy](radioctl-compatibility.md) · [Canonical frame vectors](../tests/vectors/radioctl-1.1.json)

## Frame and transport

A binary frame contains exactly four unsigned header octets followed by the
body. Multi-octet integers in bodies are little-endian. Signed integers use
two's complement. There is no padding, native structure layout, byte-order
marker, sequence checksum or implicit body length on the binary frame.
A transport MUST convey frame boundaries and ordering.

| Offset | Field | Values |
| --- | --- | --- |
| 0 | Kind, u8 | 0 request, 1 reply, 2 event |
| 1 | Token, u8 | 1–255 for requests/replies, 0 for unsolicited events |
| 2 | Code, u8 | Operation or event, according to kind |
| 3 | Scope, u8 | Radio index 0–31, or 255 for device-level HELLO |

Body length is 0–4096 bytes, so a frame is at most 4100 bytes. A device MAY
advertise a smaller request body limit. Packet events have a u16 payload
size and at most 255 metadata bytes. A 1.1 descriptor limits the maximum
RX payload to 3838 bytes so it always fits with maximum metadata.
Current negotiation bounds are 32 radio instances and 4096 descriptor
bytes per instance.

The serial encoding is `@`, two ASCII hex digits per binary byte
(case-insensitive), then LF or CRLF. No spaces are permitted. A message
can span any number of transport reads, and one read can contain multiple
messages. A new `@` abandons an incomplete previous message. Receivers
MUST discard malformed hex, oversized records, bare CR, and invalid frame
lengths, and resynchronise at a subsequent marker. Non-framed banner text
is ignored. A malformed serial record has no reply guarantee. Terminating
a rejected or abandoned serial write MUST NOT trigger a replay. Read and
write calls MAY be partial. The Linux CLI uses raw 115200 and asserts DTR and RTS.

Examples of wire lines:

```text
@000101ff01
@010101ff000101010202524144
@002a0a0001
@012a0a000000
@02030100020003050107dead
```

The lines are a HELLO request, a 1.1 HELLO reply for one radio with
illustrative identity `RAD` and firmware 2.2, an effective READ_CONFIG
request, a reply reporting no effective configuration, and a two-byte
packet with configuration ID 7.

## Ownership and correlation

The transport binding MUST provide one owning command stream per device.
A client MUST have at most one command awaiting its reply. A reply MUST
echo the request's token, code and scope and MUST contain a result byte.
A success reply's remaining bytes follow the operation schema below.
A rejected request MUST start no operation and emit no token-bound events.

Each accepted RX, ACQUIRE, TX or vendor operation defined as asynchronous
owns its token until one terminal completion. A client MUST NOT reuse a
token while an operation or its undelivered events can still refer to it.
Token-bound events MUST use the same radio and token. A token-bound event
can precede the acceptance reply if acceptance is guaranteed. The
completion MUST follow all events for that operation and leave its
hardware resources settled. Token zero is permitted for unsolicited
observations and extension events. Packets and completions always have
a nonzero operation token. Events with an unknown or retired nonzero token, crossed
radio scope, or contradictory configuration ID MUST cause the current
session to fail rather than attribute samples to another operation.

A missing reply makes that transaction's result uncertain. The client MUST
end that session and MUST NOT replay TX. Application event-wait timeouts are
separate from command timeouts. A client MAY cancel a known operation after
an application wait timeout. On stream closure a device MUST release
receive operations and MUST safely stop or bound a committed transmission.
It MUST discard queued event ownership before accepting a new stream.
A reopened stream negotiates again. Neither requests nor tokens survive
ownership loss. A restart that leaves the physical transport present MUST
end the application session or reject operations whose context it lost.
The host MUST treat stale replies, queue overflow and interruption as
observable failures. It MAY report malformed serial records separately.

## Mandatory and optional operations

A 1.1 device MUST support HELLO, DESCRIPTOR, CONFIGURE, STATUS, CANCEL and
at least one of RX or ACQUIRE. All other operations are negotiated through
the descriptor. A request for an unsupported operation MUST receive
UNSUPPORTED when its header can be correlated. ABI 1.2 has a
[direction-independent minimum contract](radioctl-abi-1.2.md#minimum-device-and-operation-contracts).

| ID | Operation and scope | Request | Success body after result |
| --- | --- | --- | --- |
| 1 | HELLO, scope 255 | Requested major u8, followed by minor 2 for an [explicit upgrade](radioctl-abi-1.2.md#negotiation) | Major u8, selected minor u8, radio count u8, firmware major and minor u8 each, 1–255 UTF-8 identity bytes |
| 2 | DESCRIPTOR, per radio | Offset u16 | Total u16 and a nonempty contiguous byte slice from offset |
| 3 | CONFIGURE | Configuration | New committed identifier u8 |
| 4 | RX | Descriptor-ordered argument words | Empty, operation accepted |
| 5 | ACQUIRE | Configuration followed by descriptor-ordered argument words | Empty, operation accepted |
| 6 | TX | 1–advertised maximum payload bytes | Empty, operation accepted |
| 7 | CANCEL | Active operation token u8 | Empty, cancellation accepted |
| 8 | STATUS | Empty | State u8, then metadata TLVs |
| 9 | RSSI | Empty | Metadata TLVs, or BUSY if pending or unavailable in current state |
| 10 | READ_CONFIG | View u8, 0 committed or 1 effective | `00` absent or `01` + ID u8 + configuration |
| 11 | SLEEP | Empty | Empty after entering a safe sleeping state |
| 12 | TX_POLICY (optional) | [Airtime query or explicit arm](radioctl-abi-1.2.md#optional-tx-airtime-policy-extension) | Airtime policy status |

All per-radio operations use the scope byte to select the instance.
DESCRIPTOR offsets begin at zero and advance by the number of bytes
received. The descriptor MUST remain immutable within the session.
The firmware MAY choose any chunk size that fits the frame and
remaining bytes.

A configuration is a family ID u8 followed by u32 words in the order
listed for that family. Operation argument words follow the operation
schema's order. Words use the exact canonical encoding in
[descriptor annotations](radioctl-descriptors.md). A negotiated
[ABI 1.2 extended frequency](radioctl-abi-1.2.md#tag-17-extended-canonical-frequency)
uses an eight-byte word in its declared position. A request with an
invalid size MUST be rejected or discarded as a malformed frame before
hardware action.

Configuration has four distinct stages: requested, host-validated,
device-committed and effective on hardware. CONFIGURE MUST validate all
parameters and hardware policy independently before committing. Its reply
identifies a committed set of values and MAY precede hardware activation.
It MUST NOT transmit. A commit during active RX, ACQUIRE or TX is BUSY
unless a separately defined operation allows it. READ_CONFIG view 0 MUST
return the persisted-for-this-session/device committed value, or absent.
View 1 MUST return the configuration the device has confirmed at the
hardware boundary, and absent while resetting, faulted, disabled or
otherwise unable to verify it. Runtime visibility of both views does not
promise persistence over power loss. A device that enters idle with a
verified configuration MAY continue to return it in view 1.

If applying the hardware settings fails, the device MUST report fault
or unavailable effective state. It MAY retain the committed candidate.
A host MUST report that distinction rather than claim successful hardware
application or silently restore defaults. The CLI checks committed and
effective readback. When necessary it opens a temporary RX operation,
verifies the result and cancels it. This uses reception only. A
configuration ID is scoped to the radio and may wrap. Use the operation
token and its configuration context together to identify an observation.

CANCEL requests cancellation at an allowed point. Its command reply
acknowledges the request, not the termination. The operation completes
with CANCELLED when the cancellation wins, or with its natural result
when completion won the race. A request for a terminal or foreign token
MUST be rejected. A bounded non-cancellable TX operation MAY reject
cancellation by policy, and MUST still complete or terminate safely on
hardware disable. All tested incoming data, including malformed or
out-of-range requests, MUST leave firmware TX safeguards active.

## Lifecycle and shared resources

| State | Name | Next states and meaning |
| --- | --- | --- |
| 0 | IDLE | Ready to commit settings, begin an operation or sleep |
| 1 | STARTING | Initialisation or transition to RX/acquisition, idle, disabled or fault |
| 2 | RX | Continuous RX active. Cancellation ends it. A declared guarded TX may run alongside its logical ownership |
| 3 | ACQUIRING | Bounded acquisition active, then idle, disabled or fault |
| 4 | DISABLED | Physical control prevents radio activity. Release permits reinitialisation |
| 5 | FAULT | Hardware or communication fault. Device may enter recovery or remain faulted |
| 6 | SLEEPING | Optional quiescent state with resources released. On devices that advertise sleep, CONFIGURE wakes or explicitly rejects |
| 7 | TRANSMITTING | Optional precise live state while bounded TX is active |
| 8 | RECOVERING | Optional precise live state while essential recovery is underway |

The device MUST enforce shared-resource exclusion independently. A
resource group can be advertised in the descriptor. STATUS can identify
temporarily unavailable operations using metadata 18. A shared conflict
has its own rejection code. An acquisition operation owns its hardware
transition and cleanup. The application chooses the next visit. TX requires an
explicit request. Discovery, descriptors, configuration, recovery, and
sleep MUST NOT initiate TX.

## Events and results

| Event ID | Body |
| --- | --- |
| 1 packet | Payload bytes count u16, metadata bytes count u8, metadata TLVs, payload bytes |
| 2 observation | Flag mask u16, metadata TLVs |
| 3 completion | Outcome u8, metadata TLVs |

The receiver MUST check that packet lengths consume the precise frame and
do not exceed the descriptor. TLVs have tag u8, length u8, and exactly
that many bytes. Unknown metadata are retained as bytes by the host,
including when the host cannot interpret the containing extension.
Duplicate metadata IDs are invalid. Supported precision and units are
defined in the [registry](radioctl-registry.md). Absent measurements
remain absent. These payloads are demodulated packet bytes.
Senders MUST NOT use event codes 0 or 240–255. Receivers MUST reject
those codes and preserve unrecognized events in the remaining space.

Devices SHOULD attach configuration ID to packet, observation and
completion events when known. A host MUST check that a declared ID is
consistent across the operation and bind the known configuration to that
token. Older devices may omit the ID and remain attributable through the
request context alone. A loss or coalescing counter, where exposed, MUST
describe the scope and wrap width. Saturating a host event queue MUST
cause explicit failure, never silent replacement of older samples.

A failed command reply contains a nonzero
[result code](radioctl-registry.md#errors), followed optionally by detail
TLVs. Detail 1 is offending parameter ID u8, 2 is minimum u32, 3 is
maximum u32. These words use the parameter's declared encoding. Unknown
details MAY be displayed as hex. Event outcomes, radio state and
manufacturer restrictions are independent of the transport error model.
