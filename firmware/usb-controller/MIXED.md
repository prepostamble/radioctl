# Building a mixed controller

Use [the direct engine](PORTING.md) for one radio. Keep the indexed
`FW_RADIOS` build for identical instances with a shared descriptor. Use
[the controller](core/controller.h) when the descriptors, drivers or
operation lifetimes differ. These are build choices. There is no runtime
registration, dynamic allocation or host-side driver selection.

## Session and backend ownership

[ABI 1.2](../../docs/radioctl-abi-1.2.md) already negotiates one device
identity, firmware version and radio count. DESCRIPTOR offsets, subsequent
commands and events have a radio scope. The unmodified Session reads one
descriptor per scope. Tag 11 describes an exclusive resource group. The
ABI does not need to encode board wiring, scheduler details or the
implementation of a shared ledger. A host cannot infer independent TX
allowances from two descriptors.

The new registry accepts native 1.2 instances only. No mixed minor-version
negotiation takes place. HELLO at scope 255 goes to slot zero, which answers
for the controller. All endpoints use the same negotiated flag and require
explicit 1.2 selection. Older single-radio builds keep their existing ABI
views. The linker includes only the selected path.

1. Generate one header per scope using [emit](core/generate.py) and a common
   identity/version. Add `FW_ENDPOINT` (unique C symbol), `FW_SCOPE`
   (zero-based index), `FW_COUNT` and, for deferred TX, `FW_DEFERRED_TX`
   in milliseconds. Use [generate.py](examples/mixed/generate.py) as an
   example. Describe actual RX/TX limits, readback, formats, optional
   operations and shared resource membership. A generator validates descriptor
   syntax but cannot prove the driver implements it. Exercise both valid and
   malformed wire configurations against each decoder.
2. Compile [node.c](examples/mixed/node.c) or an equivalent entry unit once
   per radio with the corresponding header directory, platform, backend and
   optional policy include paths. Include `endpoint.h` last. The engine
   includes `backend.h` and, only when TX exists, `policy.h`. Driver-private
   statics must be local to this unit or addressed through explicit instance
   storage. Supply `backend_busy()` even on a TX-only node, plus shutdown,
   which must leave outputs safe. `fw_index` is local zero inside a node.
   Use `FW_SCOPE` for controller-wide resources. The registry assumes flat
   addressable memory for its shared input.
3. Define a const array of instance pointers in scope order. Supply ABI
   constants, `FW_FRAME_MAX` for the largest request body and include
   `controller.h` once. `controller_init()` initializes the platform once,
   checks slot numbering, count and request capacity, then initializes each
   endpoint. Initialize shared accounting exactly once before admission.
   See [native](examples/mixed/main.c) and [RP2040](targets/rp2040/main.c).
4. Use the existing [frame or stream adapter contract](PORTING.md).
   Ticks run for every instance even while a writer stalls. Commands and
   frame delivery are serialized. The controller borrows the selected header
   and payload until `fw_sent()` or disconnect. Never retain pointers to the
   shared request across service calls. Snapshot asynchronous TX data
   before returning. The single stream still has head-of-line blocking.
5. On loss, discard partial framing, disconnect all engines, abort deferred
   TX, cancel or drain RX and keep committed accounting. Negotiate again
   before use. On final shutdown call `fw_shutdown()` to quiesce every slot.
   Never restart a command during recovery. A backend recovering from a
   fault must restore or explicitly invalidate effective settings.

Live tokens are unique across this session. Configuration identifiers,
deadlines and terminal results are private to each slot. CANCEL addresses
only its own scope. The controller rejects token collisions, holds exclusive
groups through terminal processing and selects pending events round-robin.
A token retired during encoding cannot be reused over a partially emitted
frame because command dispatch is blocked until that frame is released.
Hardware must additionally quiesce and drain IRQ sources before reuse.
A raw edge has no trustworthy operation identifier.

## Reference topology

| Scope | Virtual modem | RX / TX bytes | TX lifecycle | SPI | RF path |
| --- | --- | --- | --- | --- | --- |
| 0 | Chirp, 868.1 or 868.3 MHz, 125 kHz, SF7 or SF8 | 96 / 96 | Deferred, 500 ms | A | Dedicated |
| 1 | FSK, 433.92 or 434.12 MHz | 32 / 32 | Synchronous FIFO | A | Group 9 |
| 2 | FSK monitor | 16 / 0 | Absent | B | Group 9 |
| 3 | FSK beacon | 0 / 16 | Deferred, 80 ms | B | Dedicated |

The [chirp driver](examples/mixed/chirp/backend.h) retains an absolute
frequency and spreading factor. The [FSK driver](examples/mixed/fsk/backend.h)
retains a channel, rate divider and format. FSK short frames are limited
to eight bytes. Long frames use the per-slot limit. The channel map comes
from the descriptor. Both modems share a memory FIFO and switch model,
not registers or a configuration parser. Neither emulates chip timing or
implements a physical transceiver. TX remains a token-bound operation on
the wire even when the driver finishes synchronously.

[Resources](core/resources.h) belong to a single foreground executor.
Claim SPI only for a transaction. Claim the antenna before activation and
release it after RF is off. The registry rejects conflicting operations
even for raw clients. The physical path must still be gated at the board.
The model checks scope and launch generation for delayed TX notifications
and refuses generation wrap. A real driver needs peripheral status,
interrupt acknowledgement and a confirmed idle state as well. A fault
in one slot releases its path and leaves unrelated slots serviceable.
A shared bus or accounting fault can affect its entire domain.

## Accounting and durable storage

[The example domain](examples/mixed/budget.c) has a **synthetic** 400 ms
limit, one 60 s window and 500 ms cutoff margin. All transmitters spend
from that domain, even on different virtual bands. The chirp calculation
uses an explicit header, CRC, coding 4/5 and eight preamble symbols. FSK
charges for payload plus eight bytes at the selected rate. Durations round
up to milliseconds. The virtual model assumes emission is bounded by the
computed duration independently of delivery of a completion indication.
The deadline bounds the operation. Never substitute that assumption for
a measured worst-case RF bound. Storage consumes zero virtual time and a
clock change during admission blocks launch. A hardware port must budget
commit, scheduling and cutoff time or use a separately enforced cutoff.

`LEDGER_CONCURRENCY` defaults to one. The reference allows three pending
charges. Foreground reservations are serialized and committed before
launch. Failed, interrupted and cancelled attempts retain the charge.
The entire debt expires together after the latest possible end plus the
window. This can over-restrict sustained traffic. Policies with different
domains should bind one gate per true domain and apply stricter per-slot
guards before admission. Never open a new gate on backend recovery.

[The MCU journal](policy/journal.h) requires at least two independent
erase units, an immutable device/domain/policy binding, a trusted clock
epoch and a separate durable, rollback-resistant generation anchor.
A slot callback maps the first 64 bytes to the medium and handles page
alignment, programming width, physical padding, ECC and durability barriers.
The little-endian record contains the following fields.

| Offset | Bytes | Meaning |
| --- | --- | --- |
| 0 | 8 | RCTL magic, schema 1, three reserved zeroes |
| 8, 16, 24 | 8 each | Binding, epoch, generation |
| 32, 40 | 8 each | Written and expiry times in continuous milliseconds |
| 48, 52 | 4 and 8 | Debt in policy units and reserved zeroes |
| 60 | 4 | CRC-32 over bytes 0 through 59 |

Only a trusted factory process may commission a never-used zero anchor.
A failed boot read must never invoke commissioning. Write generation
`n+1` to its slot modulo the ring size, leaving generation `n` intact.
Erase, program, sync and compare a full readback before advancing the
independent anchor. A lost acknowledgement after advance leaves the new
charge in force. Before advance there has been no authorized launch.
Only the anchored page can be loaded. Never fall back to a cheaper old
record. Unknown versions, wrong bindings, changed epochs, lost state,
exhausted counters and uncertain writes close admission. Plan controlled
migration or an independently verified full exclusion period before any
recommissioning. The anchor must survive power failure atomically or
signal an invalid state. Rotate slots to distribute erases. Budget one
program, one erase and one anchor advance per reservation, including
attempts that fail after admission. Qualify the anchor's own endurance.

CRC detects accidental corruption and provides no authentication. Use
protected storage or an authenticated provider if malicious modification
is in scope. The platform clock must detect stops, jumps in either
direction, reset and unacceptable drift. The gate can detect a decreasing
sample but cannot detect a lying or fast RTC by itself.

The [file fixture](examples/mixed/storage.c) uses real writes, fsync,
readback, exclusive file locking and a separate counter with complement.
It models a trusted anchor only for isolated process tests. It cannot
protect against rollback of both files, host tampering or filesystem
power loss. The third argument is a virtual clock for tests only.
Run `make mixed` then use a fresh directory for a local smoke test.

```sh
store=$(mktemp -d)
printf '@000101ff0102\n' | build/native/mixed "$store" factory 1000
printf '@000101ff0102\n' | build/native/mixed "$store" resume 1000
```

The private colon commands inject faults, completions and virtual time.
Only the host fixture contains these controls. Neither the CH552 firmware
nor the RP2040 build accepts a host clock or implements commissioning.
See the [validation and hardware checklist](validation/heterogeneous.md)
before adapting this model.
