# Heterogeneous controller validation

Compared `2fa141b` with `0e0d6ae` in clean Git archives. The [machine-readable
comparison](heterogeneous.json) records revisions, image SHA-256 hashes,
linker measurements, toolchains and test counts. No flashing, radio
transmissions or physical measurements were performed.

## What was demonstrated

The existing Python client negotiated one device and four independent
descriptors. The [native tests](../tests/test_mixed.py) drove the same C
operation engine as the constrained firmware. The [mixed porting guide](../MIXED.md)
documents the per-slot packet limits, channels and resource bindings.

| Test | Result |
| --- | --- |
| Controller regression | 61 baseline and 74 final tests passed in both normal and nonrecovering UBSan builds. Make also ran the C executables including the TX pin, flat scanner and journal fixtures. |
| Native subset | 44 passed, including scoped host conformance with RX exercises on slots 0–2 and discovery/status on the TX-only slot. |
| Host and adapter | 78 host and 7 Reticulum tests passed, including Linux sockets and pseudo-terminals. |
| Virtual CLI | LoRa, FSK, restricted, OQPSK, UWB and ABI 1.2 UWB passed discovery, status and RX. ABI 1.2 TX-only passed discovery and status. |
| Configuration | Rejected crossed schemas, out-of-range channels, noncanonical upper bytes and oversized FSK frames. Read back the independent settings. The production scanner also round-tripped all four bandwidths. |
| Resource isolation | Two concurrent receivers on separate paths, one blocked SPI bus, denied group conflicts, wrong-scope cancellation, active token collision and a TX on the independent bus. |
| Lifecycle | Simultaneous deferred TXs and a synchronous send. At 80 ms the beacon expired under blocked output. The chirp operation remained owned until its fault. Separately verified 499/500 ms expiry, late IRQs after token reuse and backend reset, partial-frame fault and disconnect, renegotiation and disable. |
| Accounting | A simulated 96-byte SF8 attempt reserved 298 ms. Killing the process before completion retained that charge. Three 32-byte FSK sends charged 34 ms each. All TX scopes were denied at 400 ms until expiry. Failed anchor access closed the domain while RX continued. |
| Journal | [C fault injector](../tests/test_journal.c) checked 140 interruption positions through a rotation, 512 single-bit mutations, binding and epoch changes, anchor mismatch and even wear over 36 commits. File tests covered stale, missing and truncated data, clock rollback, interruption and restart. |

The 400 ms domain is an experimental controller constraint. It is independent
of the CH552 UK policy. A file-backed restart exercises OS process durability.
It cannot prove atomic flash recovery, filesystem power-loss durability,
secure time or resistance to physical rollback.

## Constrained builds

Bytes from SDCC linker reports. IRAM includes reserved bytes. Stack is
linker capacity. Runtime high-water including interrupts remains unknown.

| Variant | Flash before → after | Δ | Free flash | IRAM | Stack | XRAM used | Tail free |
| --- | --- | ---: | ---: | --- | --- | --- | --- |
| uk-869 | 14,288 → 13,775 | −513 | 561 | 128 → 125 | 127 → 130 | 977 → 979 | 45 → 25 |
| legacy-868 | 12,619 → 12,152 | −467 | 2,184 | 151 → 146 | 102 → 108 | 658 → 660 | 355 → 359 |
| rx-433 | 11,006 → 10,552 | −454 | 3,784 | 146 → 140 | 108 → 112 | 615 → 617 | 393 → 395 |

The optimisations in `c4a5be3` store one validated bandwidth index and use
it directly for modulation, scaling and exact TX-profile checks. The
generator enforces the bandwidth order. The decoder still validates all
high bytes of narrow fields. Little-endian loads, paged token state and
a shared optional metadata emitter reduce SDCC code. UK paged XRAM grew
by seven bytes, external storage fell by five. The new XSEG start at
0x010d leaves 20 bytes between the segments. Of 45 free bytes only 25
follow the last allocation. [resources.py](../resources.py) now checks
the actual segment bounds. A trial with the complete output header in
paged memory failed the page-zero check and was discarded.

The 512-byte UK goal was reached. A further 511 bytes would be needed
for the stretch goal. No change to the cutoff, quarantine, arming,
profile validation, diagnostic fields or synchronous TX contract was
used to save space. The production tests still exercise lengths 1–255,
TX denials, SPI, cancellation, USB and the prior wire fixtures.
All three final HEX hashes equal the respective optimisation-only hashes.
The registry, journal and asynchronous TX therefore add zero image bytes
to these builds. Native symbol checks also cover the single-instance and
RX-only objects.

## Architectural review

- **Protocol.** No ABI change or host adaptation was needed. The static
  registry adds one set of function pointers and another compiled engine
  per distinct slot. It avoids heap state, packet copying at the router
  and a second implementation of the command lifecycle. Code duplication
  is a real cost for a large bank of radios. Identical radios should keep
  the indexed build. The registry has one ABI minor and uses flat memory.
  The core still implements a bounded subset of operations, fixed response
  layouts and the existing 8-bit policy handler. A novel wire operation or
  a wider policy format requires additional core work.
- **Radio.** Neither chirp nor FSK decoding, IRQ bit meanings, channel
  mapping or airtime formulas appear in the router. Another family can
  implement the documented hooks without core edits if it fits the
  existing operations. The SX scanner still owns global driver state,
  assumes one front end, uses SX commands, LoRa timings and its fixed
  acquisition sequence. Its build generator also specializes one tuning
  range. Multiple actual SX drivers need private storage or symbol
  isolation. This experiment does not link a real SX and CC driver.
- **Platform.** The same virtual source units compile for native and
  RP2040. Backend portability depends on meeting the driver's actual
  clock, pin, SPI, interrupt and memory contracts. CH552 bit variables,
  paged storage, arithmetic assembly, board interlocks and CDC remain
  target-specific. The production scanner's platform SPI signature and
  pin macros need a board binding. It cannot simply be dropped into
  the new RP transport.
- **Transport and concurrency.** Controller calls operate on frames.
  Marker bytes, hex, partial writes and stream reset live in the adapter.
  Only one frame can be on loan per session. A blocked writer delays
  other delivery and command processing, including cancellation, even
  while ticks service deadlines. Source queues are bounded. A stalled
  synchronous driver or slow flash write still delays all other calls.
  Require bounded operations or hardware cutoffs before using this design
  on a shared physical bus. There is no multicore locking, DMA ownership
  protocol or preemptive scheduling.
- **Proportion.** Session routing, operation ownership, resource locks and
  durable commit each have independent failure tests. Virtual modems
  deliberately share FIFO simulation code. Driver-specific configuration,
  framing, timing and completion semantics remain separate. There is no
  plugin loader, general graph scheduler or hardware emulation layer.

## RP2040 preparation

A clean [Pico SDK target](../targets/rp2040/) linked a Cortex-M0+ ELF
with 24,072 bytes of text, 0 data and 1,832 BSS. All four instance symbols
are present. The board proposes SPI0 on GPIO 18/19/16 (clock/out/in),
CS 17/21 and IRQ 20/22. UART0 uses GPIO 0/1 at 115200 with session
input 2 and permit input 3. RF enable 6 remains low. Pin assignments are
unverified design choices. The board has two proposed physical sockets.
Its four virtual endpoints do not exchange bytes with these sockets.
The SDK compiles bounded SPI and interrupt helpers, but unused transfer
and IRQ-consumption paths can be removed by the linker. The UART port is
a development binding. The firmware denies every TX reservation.

### Minimum physical integration and validation checklist

1. Verify actual pinout, logic levels, supply and reset sequencing,
   MISO isolation and pull states, external switch polarity and safe
   power-up defaults. Specify hardware disable and RF cutoff independently
   of software polling. Keep TX inhibited during bring-up.
2. Replace the virtual topology with two generated descriptors. Bind one
   SX instance to its BUSY, reset, DIO, TCXO and front-end controls.
   Implement the CC1101 configuration/register codec, oscillator and channel
   calibration, CS/ready handshake, GDO mapping, FIFO framing, packet
   status, overflow flush, cancellation and reset. Validate the data rate,
   deviations, filters, packet limits, CRC and timing on the chosen modules.
   Extend the SPI transaction binding for readiness while CS is asserted.
3. Measure shared-bus service latency, simultaneous interrupts, masked
   edges, FIFO overrun, bus timeouts, stale IRQ clearing and recovery.
   Demonstrate independent fault isolation and RF switching with a logic
   analyser. Verify UART reconnect boundaries, lost session detection,
   stale FIFO clearing and backpressure on the actual adapter.
4. Bind protected nonvolatile storage and a separately durable anchor.
   Validate RTC continuity, stalled clock detection, schema migration,
   power cuts throughout erase/program/commit and wear limits. Demonstrate
   that reset, reconfiguration and multiple transmitters cannot reduce debt.
5. Check known-packet reception, physical disable, RX-only silence, timer
   drift, worst-case stack, CDC reconnect, TX cutoff and actual airtime
   on controlled equipment before any deployment. Physical transmission
   requires separate authorization and an independently verified setup.

## Reproduction

Use the host environment with Reticulum installed for the adapter suite.
The [previous reproduction commands](portability.md#reproduction-and-remaining-limits)
cover host, adapter, all seven CLI profiles, firmware and UBSan.
For independent comparisons use `git archive` from the repository root
at each revision above, unpack into separate directories and run from
`firmware/usb-controller`. The measured CH552 builds used Arduino CLI
1.3.1, CH55xDuino 0.0.26 and SDCC build 13407 with the Makefile settings.

```sh
make test
make test CFLAGS='-fsanitize=undefined -fno-sanitize-recover=all'
make TARGET=native test
for v in uk-869 legacy-868 rx-433; do
    make build VARIANT="$v"
    sha256sum "build/$v/usb_controller.ino.hex"
done
```

The optional ARM build requires Pico SDK 2.1.1, CMake, Ninja, Arm GNU
12.2.1 with newlib and binutils on PATH. It needs no USB SDK submodule.

```sh
export PICO_SDK_PATH=/path/to/pico-sdk-2.1.1
make TARGET=rp2040 build
arm-none-eabi-nm build/rp2040/controller.elf | grep '_instance$'
```

The native tests require Linux/POSIX files, `flock`, a C99 compiler,
`nm`, Make and Python 3.10+. No test needs a physical device.
