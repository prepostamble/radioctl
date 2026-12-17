# Porting the radioctl firmware

The [base ABI](../../docs/radioctl-abi.md) and [minor 2 extensions](../../docs/radioctl-abi-1.2.md)
define the wire. This page defines the internal C contract for
[engine.h](core/engine.h). Use one foreground executor per session. It can serve several engines.
Includes select platform, backend, policy and transport. There is no heap,
runtime registration table or required MCU SDK.

## Choose a starting point

Run from this directory with Python 3.10+, Make and a C99 compiler.

```sh
make TARGET=native test
make TARGET=native test CFLAGS='-fsanitize=undefined -fno-sanitize-recover=all'
```

| Starting point | What it exercises |
| --- | --- |
| [minimal](examples/minimal/) | One immutable FSK mailbox, direct frame I/O, optional metadata omitted |
| [native](examples/native/) | Wide RX, timed sampling without CAD and a TX-only checksum sink |
| [portable](examples/portable/) | The same quantized backend on two platforms, partial writes, deferred TX, a receive queue and a shared simulated ledger |
| [mixed](examples/mixed/) | Four slots, two modulation backends, independent readback, shared switch and budget, persistent host fixture |
| [rp2040](targets/rp2040/) | Pico SDK cross-link of the same four virtual nodes, UART and two proposed SPI sockets with RF disabled |
| [controller](targets/controller/) | Board pin safety, specialized arithmetic, CDC, SX126x and bounded synchronous TX or RX only |

The native executables use no physical radio. The line harness accepts
`@` ABI frames and terminates an exchange with `:ok`. Colon-prefixed
stimuli including clock changes are private test controls. They must never
be compiled into a device protocol.

### Minimum changes for each port

1. **Board**. Create `targets/<name>/build.mk`, a board header and entry
   point. Select compatible sources and include directories, pins, clock
   assumptions, interlocks, descriptor inputs, policy and transport.
   Implement board pin setup before enabling interrupts. Use a distinct
   build directory and device identity. The root Makefile only selects
   the target. A build fragment can delegate to CMake or a vendor toolchain
   and own linker checks, size reports and image formats. The controller
   fragment alone stages a flat Arduino sketch and uses resources.py.
2. **Radio**. Supply `backend.h` and any private drivers. Begin with
   STATUS and one direction. Supply a descriptor generator and the
   appropriate hooks below. No USB driver, host plugin or acquisition
   algorithm is required for a new backend.
3. **Platform**. Provide `platform.h`, startup, the storage bindings and
   only the peripheral services selected by the board and backend. Start
   with [flat memory](platform/native/platform.h). For an example of a
   second clock and capture scheme see [capture](platform/capture/).
4. **Transport**. Implement a complete-frame adapter or the stream bindings
   below. Include `platform.h`, board and transport prerequisites, then
   `engine.h` and finally `hex_stream.h` for a stream. The engine includes
   `backend.h` and, only on transmitters, `policy.h`.
5. **Policy**. Choose timing and hardware restrictions for the target,
   provide admission and settlement, and separately validate the backend
   airtime model. Define which instances share each resource. Never copy
   the test sink policy to hardware.

For example, build a private minimal binary with a separate descriptor.

```sh
port=examples/minimal
mkdir -p build/my-port
PYTHONPATH="$PWD:$PWD/../.." python3 -B "$port/generate.py" build/my-port/radioctl_abi.h
cc -std=c99 -Wall -Wextra -Werror -Ibuild/my-port -I"$port" -Iplatform/native -Icore \
    "$port/main.c" -o build/my-port/check
build/my-port/check
```

## Platform and board contract

The names below are compile-time bindings. They can be functions, macros
or constants. Callbacks that take ownership of a buffer must be explicit.
Foreground code is non-reentrant. An interrupt handler records input or
enforces an emergency cutoff. It cannot call the protocol engine.

| Binding | Contract |
| --- | --- |
| `FW_ROM`, `FW_INPUT`, `FW_OUTPUT`, `FW_STORAGE` | Constant, request, header and backend storage classes. Use empty definitions for ordinary flat memory. |
| `FW_FAST`, `FW_LOCAL`, `FW_PARAM`, `FW_BIT` | Hot data, local pointers, parameter storage and boolean type. Only define backend-specific qualifiers when needed. |
| `FW_HELPER`, `FW_CHECK(expr)` | Optional inline qualifier and internal invariant check. Validate external sizes before access even with assertions disabled. |
| `platform_init()` | Establish safe levels and modes via the board initializer, configure clocks and peripheral ownership. No radio commands or policy reset here. |
| `platform_read(pin)`, `platform_write(pin,value)` | Access a single live input or output. A board supplies the direction, pull and drive configuration in board_init. Load safe output latches before enabling drivers. |
| `platform_spi(tx,n,rx,m)` | One exclusive synchronous transaction on the selected instance. Assert CS once, write n bytes, clock out m response bytes, release CS even on faults. Null pointers require zero length. No retained pointers. |
| `platform_irq_take()` | Acknowledge a captured occurrence for the selected input. A level-sensitive port may also report a still-active line. Consuming a capture never clears device IRQ registers. |
| `platform_ms()`, `platform_us()` | Unsigned 32-bit local monotonic counters in the named units. Compare unsigned elapsed durations or signed wrapped differences for deadlines shorter than half a turn. Poll before wrap makes time ambiguous. |
| `platform_delay_us(n)`, `platform_delay_ms(n)` | Minimum hardware delays with documented upper bounds. Use deadlines for long waits. |
| `platform_enter(saved)`, `platform_leave(saved)` | Save and mask the relevant interrupt source, then restore its exact prior state. Never block, sleep or call the transport inside the critical section. |

SPI mode, maximum transaction length, clock, CS setup/hold, latency and
wiring are board/backend compatibility requirements. A peripheral that
can fail must expose that fault to the backend before an operation can be
confirmed. The reference bit-banged SPI uses radio status and BUSY checks.
The SX126x port needs unsigned command lengths through 257 on the wide
target. BUSY gating lives in [sx_bus.c](backends/sx126x/sx_bus.c).
The asynchronous scanner checks BUSY itself. An external implementation
can bind the scan signals through the declarations in sx_bus.h.

Interrupt registration is static on CH552. The board selects
`BOARD_CAPTURE_INPUT` and the platform installs a rising-edge, coalescing
latch with live-level fallback. Timer 2 samples every 64 µs at 16 MHz.
Shorter pulses are unsuitable unless latched externally. The scanner
interprets the radio IRQ bits. Other ports may use interrupt vectors,
hardware capture or polling. Report the timer resolution, drift, sleep
behaviour and maximum service gap when qualifying a board. The synthetic
platforms use one tick/ms or four ticks/ms with conversion to whole ms.
The optional optimized arithmetic header belongs to the controller build.

## Descriptor and configuration contract

Use `make_descriptor` and [emit](core/generate.py) to produce
`radioctl_abi.h` from one target definition. The host decoder checks the
ROM view before emission. The generated macros include ordered offsets
relative to the family byte or argument block, widths, domains, operation
gates, maxima, metadata support and readback size. A request body needs
at least two bytes for negotiation and descriptor offsets, three for
arming, plus capacity for the largest operation. RX and TX interface
limits are distinct from physical frame sizes and request storage.

The [controller generator](generate_descriptor.py) rejects changes outside
the specialized register encoder and timing envelope. Both TX PLL bytes
and validation limits derive from the decoded descriptor. The bounded
[portable generator](examples/portable/generate.py) compiles legal ordered
wire tuples, conditional restrictions, directional packet limits and exact
register values together. Inputs off the 25 kHz grid fail without a commit.
There is no universal schema interpreter in the firmware. A backend with a
large continuous domain should generate arithmetic bounds and verify
quantization independently. Verify units and every constraint at the device
boundary. Generation cannot prove hardware performance.

Use minor 2 for immutable devices, directional operations and extended
frequency words. A minor-2-only device replies UNSUPPORTED with minimum
minor detail on the legacy probe. Dual views require a shared prefix and
equal-size final records with compatible schemas. Declare effective
readback only if the hardware can confirm it. Confirmation 7 allows
temporary RX for verification. The optional policy query in this checkout
is one byte and the emitter rejects an unrepresentable policy limit.

## Operation and backend contract

Call `fw_init()` exactly once per cold boot. It calls platform initialization,
`backend_init()` for every instance and policy initialization for TX.
Start with RF off. Initialization can enter a nonblocking reset state.
Report STARTING during initialization, FAULT on failure, DISABLED during
a hardware inhibit and IDLE only when ready. Drive reset and recovery
from `backend_tick()` with bounded waits. Invalidate effective configuration
on reset or fault. Reapply a committed candidate only after hardware
confirmation. Never replay TX during recovery.

- `backend_state()` returns the ABI state. `backend_status()` appends
  supported TLVs. Empty metadata hooks can be no-ops. Optional
  `backend_rssi()` owns its reply. Return BUSY when no valid sample exists.
- `backend_busy()` covers all transitions that exclude admission.
  `backend_enabled()` samples the live interlock. The driver must enforce
  it at RF startup and during every wait. A scheduler poll alone cannot
  guarantee a hardware cutoff.
- `backend_configure(false)` validates exact length, family, canonical
  little-endian values and cross-field restrictions before changing any
  committed field. Failure leaves the old commitment and identifier intact.
  `backend_configure(true)` stages a separate one-shot configuration.
  `backend_effective()` indicates confirmed hardware state when advertised.
  `backend_encode_configuration(effective)` appends the family and ordered
  values. The engine supplies presence and ID. Hide an unconfirmed view.
- `backend_rx_valid()` validates RX arguments. Only after admission does
  the engine bind the token and call `backend_start(op)`. Clear previous
  observations and set `backend_done` to CTL_PENDING. On completion publish
  one outcome after hardware stops. An immediate start failure can return
  a terminal fault through this path. Acquisition strategy belongs entirely
  to the backend. The timed native sampler has no CAD or PHY-specific IRQs.
- `backend_cancel()` initiates cancellation or a safe drain. A CANCEL
  reply acknowledges the command. The original operation still owns its
  completion. Preserve a natural result that already won the race. Keep
  busy true until late IRQs and FIFO work can no longer attach to new input.
  Even an input device without CANCEL needs a safe disconnect path.
- An unadvertised operation has no handler and receives UNSUPPORTED on
  a correlated request. Reject conflicting work before starting hardware.
  Observations precede packets and then completion for an input operation.
  Use `backend_observations` and `backend_observation_metadata()` only when
  advertised. Metadata writers use field, field16 or field32. A configuration
  ID can wrap. Bind it to the actual operation and its radio.
- A session disconnect cancels or drains work and drops partial events.
  It preserves budget, arming and committed settings. For orderly power-down
  define `FW_MANAGED_SHUTDOWN` and implement `backend_shutdown()`. Call
  `fw_shutdown()` before disabling clocks. This ends the session, settles
  outstanding TX and quiesces each instance. A board with an immediate
  bootloader transition needs a hardware-safe output shutdown path too.

## Transmission and accounting

Every transmitter must implement `backend_tx_ready()`, `policy_init()`,
`policy_admit(length)` and `policy_finish(length,sent)`. Only TX may reach
a physical start. A declared policy uses zero for a reservation, positive
retry milliseconds for defer and policy_closed for denial. Without that
extension, admission returns an ABI reply code. Arming, wait, flags, used
and estimate hooks follow [the controller bindings](targets/controller/policy.h).
A denied request starts nothing. Every admitted attempt settles exactly
once. Treat failed, interrupted or ambiguous attempts conservatively.

| Execution model | Driver contract |
| --- | --- |
| Bounded synchronous | `backend_send(data,length)` returns success after RF stops. It may use two preceding header bytes as scratch. Validate total start, BUSY, cutoff and recovery time against host timeouts. The controller uses this path. |
| Deferred | Define `FW_DEFERRED_TX` as the positive millisecond deadline before including the engine. `backend_tx_start(data,length)` consumes the request before returning PENDING or a terminal outcome. `backend_tx_poll()` advances once per service call. `backend_tx_abort()` must guarantee RF off and invalidate stale completions before returning. Use a hardware cutoff for asynchronous hardware that cannot provide this guarantee. |

Deferred TX exclusively owns its radio. A target that requires concurrent
logical RX cannot select this mode. Commands, status and other instances
remain serviceable. The engine checks disable, optional policy health and
deadline before polling. Abort on admitted cancellation, expiry, lost
session or inhibit. The original TX token stays owned until its one
completion is staged or the session is discarded. Optional macros
`backend_tx_snapshot()` and `backend_tx_metadata()` preserve result-specific
metadata. The host CLI still has its own completion timeout. Applications
running longer transactions must choose a suitable wait with the existing
session API. Never retry an uncertain TX automatically.

[rolling.h](policy/rolling.h) handles reservation and bucket expiry with
target geometry. The target supplies measurement validation and charge,
and [airtime.h](backends/sx126x/airtime.h) supplies the fixed PHY estimate.
The UK target boots disarmed and quarantined. A failed measurement latches
a fault and retains the full reservation. The legacy target requires a
separate reservation bit and the full quiet interval after attempts.

[checkpoint.h](policy/checkpoint.h) is an optional, conservative persistence
contract. [The journal](policy/journal.c) implements rotating records and
an external commit anchor. The [reference port](MIXED.md) exercises
actual file writes and simulated device failures. Supply `clock_read(uint64_t *)`
in controller-owned continuous milliseconds, `ledger_load(record *)` and
`ledger_store(const record *)`. A successful store means atomically durable
before any physical start. Authenticate the policy version, device binding,
integrity and freshness independently, reject rollback and missing records,
and explicitly provision the initial empty record. Clock validity includes
loss of power, stalls, jumps, uncertainty and rollover. Never accept host
wall time. Set LEDGER_RETENTION_MS to cover a full conservative window
plus worst-case reservation-to-RF-end latency, including storage, startup,
clock error and cutoff. LEDGER_LIMIT bounds debt. All charges expire together.
No refunds are made, including on abrupt loss of RAM. Deny on provider
failure or overflow. This component alone supplies neither an RTC nor
storage protection, arming, interlocks or regulatory policy. The CH552
does not select it.

## Session, instances and buffers

| Owner | Storage and lifetime |
| --- | --- |
| Session | Negotiated view, request, header, stream cursors, selected output owner and round-robin cursor. Exactly one command is being decoded or one output frame is borrowed. |
| Radio | Committed and active identifiers, hardware state, operation slots and packet queue. |
| Operation | Token, captured configuration, progress, deadline, retained TX data if needed, outcome and completion metadata. |
| Shared resource | Bus arbitration, power gates and shared reservations. A target must enforce resource exclusion even for clients that ignore descriptors. |

For the indexed build, FW_RADIOS defaults to one. A larger count requires BACKEND_INSTANCED and
for TX also POLICY_INSTANCED. Supply independent storage indexed by fw_index
and initialize any shared provider once. This path shares a descriptor. The engine visits every instance per tick and restores the
output owner. Ready events are selected round-robin. A single wire can
still block delivery to every radio. The two-radio fixture tests independent
operation and a shared reservation.

For unlike radios compile one [endpoint](core/endpoint.h) per translation
unit and one [controller](core/controller.h) per session. Start with
[the mixed porting guide](MIXED.md). Each engine owns its header and
descriptor. The controller owns the shared request, negotiation and
borrowed frame. Call controller_init once and check its return value.
Keep all executor calls on one core. Only the IRQ mailbox may be written
concurrently by interrupt handlers.

For a frame adapter fill `request` and set `in_length` including the four-byte
header. Call `fw_command()` and deliver `output[0..out_length)`. Call
`fw_tick()` regularly even under backpressure and `fw_event()` when idle.
Never submit another request over borrowed output. For a packet append
`backend_packet_byte(i)` up to `backend_packet_size`. Those bytes, their
metadata and the packet owner must remain stable until `fw_sent()`. Call it
only once the complete frame is owned by the transport. The engine clears
`backend_packet_pending` and invokes optional `backend_packet_release()`.
A queue can then expose its next entry. Bound that queue, record overflow
and never overwrite its head. Drop orphaned input through
`backend_packet_drop()` and clear any remaining queue via
`backend_discard_queue()` on session loss.

For a byte stream call `stream_poll()`. Supply io_lost, io_busy,
io_available, io_read, io_try_write and io_flush. A false io_try_write
means zero characters accepted. The encoder retries exactly that character,
including either nibble, marker, CR or LF. The optional IO_ATOMIC_SLICE
specialization requires io_busy to guarantee space for all 51 characters
until flush, and uses io_write. Only select it for a proven reservation.
On disconnect latch even a fast close/reopen, discard transport queues and
reset partial framing. The stream calls `fw_disconnect()` automatically.

The static header buffer defaults to 32 bytes and allows 31–255. Check
the maximum identity, readback, descriptor page and every possible TLV
combination. The generator checks the readback size and the compiler checks
the identity. SDCC omits runtime assertions. Bounds on metadata and FIFO
lengths must be verified independently. Payload and request cursors widen
independently and use separate storage.
