# Firmware portability review, second pass

This review compares the source baseline `021aecf` with implementation
`65d5177` on `main`. The [internal contracts](../PORTING.md)
and [linker measurements](portability.json) accompany the review. Only
firmware and experimental fixtures changed. Host software and wire definitions
are unchanged. No board was flashed, no physical radio was exercised and no
release was published.

## Findings and resolution

| Finding at baseline | Resolution and evidence |
| --- | --- |
| Radio reset, BUSY gating, pin setup and radio IRQ sampling lived in MCU sources. The scanner contained SDCC assembly and memory keywords. | Board initialization and fast arithmetic moved to the target. The MCU provides a generic pin capture, SPI transaction, time and storage bindings. The SX126x driver owns BUSY semantics. [flat_sx.c](../tests/flat_sx.c) runs the production scanner with flat memory, a simulated bus and no CH552 or Arduino dependency. |
| Startup depended on the first polling tick. | Explicit backend initialization starts reset with the interlock sampled. Foreground ticking handles startup, fault backoff, cancellation and recovery. Managed shutdown disconnects and quiesces the tested portable backend. |
| Blocking TX prevented independent command and deadline service. | Deferred submission copies the borrowed request before returning. The engine checks health, interlocks and deadline under wire stalls. Cancellation and loss settle the reservation. The compact hardware targets keep bounded synchronous execution. |
| The rolling accounting code contained the fixed LoRa model and target assumptions. | [Rolling reservations](../policy/rolling.h), [PHY estimate](../backends/sx126x/airtime.h) and [measurement policy](../targets/controller/tx_policy.c) have distinct owners. A new physical-entry reservation check closes the legacy transmitter's reliance on its sole caller. |
| There was no safe interface for controller-owned nonvolatile accounting. | The optional [checkpoint gate](../policy/checkpoint.h) writes the full debt before launch and retains uncertain charges. Simulated failures cover write rejection, invalid records, clock loss, rollback, interruption and reboot. No production time or storage provider is included. |
| The host validated a descriptor while backend bounds and register bytes were handwritten separately. | The generator emits offsets, widths, domains, sizes and feature gates. The target validates the specialized encoder's supported field shapes, metadata and TX envelope. The finite modem compiler derives legal tuples, conditional format limits and exact hardware register codes from the descriptor. [Negative tests](../tests/test_schema.py) check descriptor drift. |
| The stream assumed a whole slice could be accepted. | Byte acceptance now controls progress through marker, hex digits and terminator. The controller explicitly opts into reserved slices. A queued backend retains its borrowed head and counts overflow. Session loss drops incomplete output. |
| One global radio mixed transport state with configuration and token ownership. | Independent indexed storage, shared session, round-robin event selection and explicit shared admission are tested for two homogeneous radios. One-radio targets compile out iteration and indexed storage. |
| Generic build rules assumed Arduino. | The top-level Makefile dispatches target build fragments. The native target builds without Arduino. Only the controller target invokes SDCC resource checks. |

The guard against unsupported combinations is deliberately narrow. The core
rejects deferred TX combined with a mandatory active RX. The controller
requires a command count that fits the entire FIFO upload. An unsupported
operation, malformed configuration or denied reservation cannot trigger a
driver launch through the engine. Hardware drivers remain trusted C code.
There is no sandbox against a malicious driver issuing its own SPI commands.

## Validation

| Check | Baseline | Revised |
| --- | ---: | ---: |
| Firmware regression tests | 34 passed | 61 passed |
| Same suite under nonrecovering UBSan | 34 passed | 61 passed |
| Host regression and compatibility tests, including sockets and PTYs | 78 passed | 78 passed |
| Reticulum adapter with RNS 1.6.2 | 7 passed | 7 passed |
| Standalone native subset | — | 33 passed |
| Documented virtual host conformance cases | — | 7 passed |
| Clean versus working-directory image hashes | 3 matched | 3 matched |

The native subset overlaps the full suite. Both low-level TX executables and
the minimal frame fixture also passed. The new flat SX126x executable checked
255 payload bytes from the simulated FIFO through the production engine.
The complete host run used local Unix sockets so no sandbox-related test skips
were counted as passes. The virtual CLI cases covered LoRa, FSK, restricted,
OQPSK, UWB, ABI 1.2 UWB and ABI 1.2 TX only.

The [portable fixture](../examples/portable/) runs one backend with a
polled counter and byte exchanges, then a down-counter, latched interrupts
and bitwise exchanges. Both are software models. The same flat platform
also runs the earlier mailbox, timed acquisition, wide receiver and TX-only
sink. [Wire tests](../tests/test_portable.py) exercise an FSK schema with
64-bit frequency, 25 kHz steps, two rates, conditional 16/300-byte formats,
and no RSSI, CAD or SNR. Invalid tuples preserve the previous commitment.
Register readback failure produces a fault and recovery never replays TX.

One test holds a 300-byte TX for 9,999 virtual milliseconds while the
other radio receives. It checks the retained bytes, a shared budget denial
and one completion. Other tests cross a 32-bit clock wrap, expire a
10,000 ms operation during backpressure, cancel and reuse a token, inject
a stale interrupt before the next launch, drop the link during the TX
reply and interrupt a maximum-size RX. The tests also exercise one-character
writes, queue overflow, missing metadata and repeated renegotiation.

Existing [TX coverage](tx255.md) continues to exercise lengths 1 through
255, the single 257-byte SPI upload, failed starts, 500 ms host cutoff,
radio disable, full reservation on uncertainty, exhaustion, quarantine
and explicit arming. The RX-only map contains no radio_transmit symbol.
The original descriptor and event replays remain in the test suite.

## CH552 cost

Values are linker bytes. The toolchain was Arduino CLI 1.3.1, CH55xDuino
0.0.26, SDCC 4.2.2 build 13407, internal 16 MHz and --opt-code-size.
Each variant's clean export produced the same HEX bytes as its corresponding
working build. The [JSON](portability.json) includes hashes, USB reservation,
per-object sections and stack availability.

| Target | Flash before → after | Change | Flash free | IRAM reserved | Stack available | XRAM used | XRAM free |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| uk-869 | 14,216 → 14,288 | +72 | 48 | 128 → 128 | 127 → 127 | 976 → 977 | 47 |
| legacy-868 | 12,577 → 12,619 | +42 | 1,717 | 151 → 151 | 102 → 102 | 658 → 658 | 366 |
| rx-433 | 11,384 → 11,006 | −378 | 3,330 | 150 → 146 | 106 → 108 | 628 → 615 | 409 |

The section deltas account for the flash differences.

- UK adds 24 bytes in the scanner for explicit startup, two across the
  separated board/SPI/BUSY objects and 46 in the policy object. The policy
  split adds an extra byte of SDCC XRAM temporary storage for charge
  computation. The UK sketch's CSEG is unchanged at 4,080 bytes. An inline
  settlement experiment exceeded flash and was rejected.
- Legacy adds 24 bytes for scanner startup, two at the hardware boundary,
  eight for reservation handling in the sketch and eight at physical TX
  entry. The reservation uses one additional bit without increasing
  reserved IRAM.
- RX-only replaces the old 684-byte HAL with 288 bytes of board and SPI
  code. It no longer links unused command, BUSY wait or standalone pin
  diagnostics. The scanner adds 24 and the sketch saves six. The discarded
  routines had no supported ABI entry points. The removed HAL accounted
  for the XRAM and static internal RAM savings. Stack placement also changed.

Runtime stack high-water, IRQ latency and jitter remain unmeasured. The
added policy helper can change call depth. The narrow UK flash and XRAM
margins warrant rechecking both the linker and real stack use on every change.

## Reproduction and remaining limits

From a fresh checkout of each revision, use the pinned toolchain above.
For the adapter, use an environment already containing Reticulum 1.6.2.
The hardware conformance example in the general guide is outside this run.

```sh
python3 -B -m unittest discover -s tests
python3 -B -m unittest discover -s adapters/reticulum
for v in lora fsk restricted oqpsk uwb; do
    python3 -B -m radioctl conformance --virtual "$v" --exercise-rx
done
python3 -B -m radioctl conformance --virtual abi12-uwb --exercise-rx --profile examples/abi12-uwb-profile.json
python3 -B -m radioctl conformance --virtual abi12-tx
cd firmware/usb-controller
make test
make test CFLAGS='-fsanitize=undefined -fno-sanitize-recover=all'
for v in uk-869 legacy-868 rx-433; do
    make build VARIANT="$v"
    sha256sum "build/$v/usb_controller.ino.hex"
done
```

On the revised tree also run `make TARGET=native test`. The optional
deferred path and checkpoint provider are tested only with virtual devices.
Instance counts above two, mixed descriptors, asynchronous DMA, actual
power-loss durability and external clock integrity have no physical evidence.
The CH552 keeps its full boot quarantine and RAM ledger. No new radio or MCU
driver is implied by these results.

Before deploying, verify CDC close/reopen during output, simultaneous IRQ
and FIFO timing, enable-line cutoff, reset and recovery, known packet
reception, timer drift, stack high-water and the maximum TX envelope on a
controlled bench. Check that the RX-only hardware stays quiescent.
Long operations require an application wait appropriate to that operation.
The existing CLI completion timeout was left unchanged.
