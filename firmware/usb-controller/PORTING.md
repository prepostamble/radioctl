# Porting the single-radio firmware

The [ABI](../../docs/radioctl-abi.md) and [1.2 extensions](../../docs/radioctl-abi-1.2.md)
define wire behaviour. The C implementation is a single static instance
compiled into a target translation unit. Include paths select the platform,
backend and policy. There is no function table, heap, registration step or
radio-specific host plugin.

## Try the smallest port

From this directory run `make minimal`. The [mailbox](examples/minimal/backend.h)
receives one byte on an immutable FSK configuration. The
[driver](examples/minimal/main.c) presents complete binary frames directly
to the engine, reads the packet before releasing its storage, then cancels
and verifies completion. It links without the stream parser, board sources
or MCU SDK. Start by copying `examples/minimal` to a new directory.

For a byte stream, `make native` builds three independent executables.
Try the ABI 1.2 minimum-minor exchange and status on the wide receiver.

```sh
printf '%s\n' @000101ff01 @000201ff0102 @00030800 | build/native/wide
```

The native harness terminates each exchange with a local `:ok` line.
Lines beginning with a colon are test controls outside the wire ABI.
The virtual TX sink computes a checksum in memory and has no RF output.

| Selection | Behaviour | What to change on a port |
| --- | --- | --- |
| [Core](core/engine.h) | Scope, tokens, negotiated view, dispatch, configuration IDs, event ordering, session cleanup | Keep shared |
| [Target](targets/controller/) | Pins, directions and sketch entry points | Select hardware, build flags, identity and descriptor |
| [Platform](platform/) | Storage qualifiers, startup, clocks, interrupt sampling and SPI | Supply the compiler bindings and hardware primitives |
| [Backend](backends/sx126x/) | Configuration validation, readback values, radio state machine, packet ownership, metadata and physical TX | Implement the radio-specific contract below |
| [Transport](transport/) | Hex framing, pacing, disconnect signals and USB CDC driver | Bind byte I/O or use a frame transport |
| [Policy](policy/) | Boot gate, admission, attempt accounting and optional policy status | Supply the device's enforced rules on TX targets |

## Build a target

1. Write a build-time descriptor with `make_descriptor` and call
   [emit](core/generate.py). See [minimal](examples/minimal/generate.py)
   and [native](examples/native/generate.py). Select the smallest truthful
   `max_request`, including configuration and argument bytes. Include at
   least two body bytes for negotiation and descriptor offsets. An airtime
   policy additionally requires the three-byte arming request.
2. Use 1.2-only discovery for directions and fields unavailable in 1.1.
   A legacy probe receives UNSUPPORTED with minimum minor detail. A dual
   view in this implementation uses identical schemas and a shared ROM
   prefix with two equal-size final records. The UK view substitutes the
   existing confirmation record for the legacy upgrade record. The
   generator validates both through the host decoder and rejects unsupported
   operations. It generates operation gates and buffer widths from the same
   descriptor. It cannot verify arbitrary backend arithmetic or claim that
   hardware implements a declared setting.
3. Put the generated `radioctl_abi.h` in a target-specific build directory.
   Include `platform.h` and then `engine.h` in one C translation unit.
   The engine includes the target's `backend.h` and, only with TX, `policy.h`.
   Use the following example with your own copy of the minimal files.

```sh
port=examples/minimal
mkdir -p build/my-port
PYTHONPATH="$PWD:$PWD/../.." python3 -B "$port/generate.py" build/my-port/radioctl_abi.h
cc -std=c99 -Wall -Wextra -Werror -Ibuild/my-port -I"$port" -Iplatform/native -Icore \
   "$port/main.c" -o build/my-port/check
build/my-port/check
```

4. For a new MCU use [platform/native](platform/native/platform.h) as a
   flat-memory starting point. Define FW_ROM, FW_INPUT, FW_OUTPUT, FW_FAST
   and FW_PARAM for memory placement, FW_BIT for a boolean, FW_HELPER for
   optional helper inlining and FW_CHECK for internal assertions. Call
   `fw_init()` once at boot. The platform must initialise interlocks to safe
   levels before radio work. Device clocks, interrupts and asynchronous
   hardware service belong in the port. Publish events from foreground code
   or provide atomic snapshots. The engine is non-reentrant.
5. Select only the needed sources. The reference builder flattens a
   compile-time selection into an Arduino sketch. Native builds use include
   paths directly. Use a fresh build directory after changing a source set.

## Backend contract

Bindings may be functions, compile-time expressions or aliases to existing
storage. All lengths are bytes. Input is the borrowed array `request` with
total length `in_length`, including the four-byte header. Reject malformed
lengths before accessing fields and reject invalid combinations before
changing committed values. Decode explicit little-endian words. Configuration
families, widths, operation arguments and IRQ semantics belong to the backend.

- **Status** supplies `backend_state()` and `backend_status()` for optional
  metadata. The stream loop calls `backend_tick()` even under backpressure.
  RX and TX use a live `backend_enabled()` interlock. Recheck it in the
  hardware path and during any blocking wait.
- **Configuration** uses `backend_busy()` to exclude hardware in transition.
  `backend_configure(false)` atomically commits a valid configuration.
  `backend_configure(true)` validates and stages an independent acquisition.
  The core assigns IDs and stores no PHY object. A backend without CONFIGURE
  uses the immutable descriptor. For READ_CONFIG implement
  `backend_effective()` and `backend_encode_configuration(effective)`.
  Append the family and ordered values only. The core supplies presence and ID.
- **Receive** validates RX arguments with `backend_rx_valid()`. The core
  assigns one input token and calls `backend_start(op)` after validation.
  Initialise `backend_done` to CTL_PENDING and clear stale observations.
  Set it to one ABI outcome when finished. `backend_cancel()` must stop or
  safely drain work, including on disconnect even when CANCEL is absent.
  Keep busy asserted until old work cannot generate more input. Cancellation
  acknowledges the request separately from the original token's completion.
- **Events** are consumed in observation, packet, completion order. Expose
  mutable `backend_observations` only for advertised ABI flags. Keep
  `backend_packet_size` and `backend_packet_byte(i)` stable while
  `backend_packet_pending` is true. The engine clears pending only on
  delivery or discard. `backend_packet_drop()` accounts for orphaned buffers.
  An interrupted FIFO read may finish after session loss. The next admission
  discards it before assigning the new token. The backend must also bound
  packet size and count overflow while the previous packet is borrowed.
- **Metadata** uses `backend_packet_metadata()`, `backend_completion_metadata()`
  and optionally `backend_observation_metadata()`. These append advertised
  TLVs with field, field16 and field32, or do nothing. The engine derives
  the packet metadata length. RSSI is a separate optional reply handler.
- **Transmit** requires `backend_tx_ready()` and `backend_send(data, length)`.
  The latter is synchronous, returns success and may reuse the two preceding
  header bytes as scratch. The core retains the TX token for the terminal
  event. Optional macro hooks `backend_tx_snapshot()` and
  `backend_tx_metadata()` retain and emit TX-specific metadata. No background
  TX queue is provided. RX and TX cannot own the same token.
- **Policy** requires `policy_init()`, `policy_admit(length)` and
  `policy_finish(length, sent)`. Without TX_POLICY, admission returns an
  ABI reply code. With TX_POLICY it returns zero after reservation, a
  positive defer time in ms, or `policy_closed`. Implement the arm, wait,
  flags, used and estimate bindings shown in [policy.h](policy/policy.h).
  Every admitted attempt reaches finish, including a failed start. Neither
  HELLO nor session loss reinitialises gates or budgets. Do not use the
  memory-only sink policy on hardware.

## Transport, storage and limits

For a frame transport put one bounded request in the input array, call
`fw_command()` and send `output[0..out_length)` when nonempty. When idle,
call `fw_event()`. For a packet append the borrowed payload after its header.
Call `fw_sent()` only when the transport has consumed the whole frame.
Call `fw_disconnect()` on session loss and discard transport cursors and
partial input. Never issue another request while output owns the buffer.

For a stream, supply the io_lost, io_busy, io_available, io_read, io_write
and io_flush bindings from [cdc.h](transport/ch552/cdc.h). Call
`stream_poll()` frequently. The reference parser services at most eight
input characters per tick and emits up to 24 binary bytes as hex per slice.
Reserve space for 51 output characters including framing. Only the transport
tracks partial input and output offsets. It may share a tick with an event.

Buffers are static. FW_OUTPUT_SIZE defaults to 32 and supports 31–255.
Size it for the largest reply or event prefix including metadata. The
generator checks readback width, and the compiler checks identity length.
For the reference backend the maxima are 32 for readback and completion,
30 for packet headers and 31 for descriptor pages. There is no packet copy
in the core. Native builds assert bounds. The SDCC port relies on the
audited fixed encoders, so rerun the host simulators and audit bounds on
every metadata change. Request and payload counters widen independently
above the 8-bit limits.

The present engine is for one radio with one receive operation and one
synchronous TX submission. It implements the operations in core/generate.py.
Sleep, vendor operations, several simultaneous radios, arbitrary dual
descriptor schemas and unbounded event queues are outside this port.
See [validation](validation/README.md) for evidence and remaining checks.
