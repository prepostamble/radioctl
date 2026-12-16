# Firmware framework validation

This page records the framework baseline at commit `56d89fe`. For current
UK TX behaviour and build sizes see [255-byte TX recovery](tx255.md).

## Scope

The baseline is public commit `866376f7548fc35522d5f9d42df132ca7d978890`
of prepostamble/radioctl, reporting firmware 2.4. Both of its transmitters
are limited to 32 bytes. The separate experimental 2.5 persistent-policy
image and 255-byte lab image lacked corresponding source in this checkout.
These results apply only to the three published targets. Do not substitute
these builds for experimental images expecting different limits or storage.

The ABI and Python host code are unchanged. The target now selects the
backend and policy at compile time. It retains the SPI buffer prefix reuse,
separate RX packet and command storage, interrupt sampling, radio state
machine, GPIO interlock, physical TX checks and USB callbacks. The
[porting guide](../PORTING.md) describes the contracts and limits.

## Linker measurements

Arduino CLI 1.3.1, CH55xDuino 0.0.26, SDCC 4.2.2 build 13407, CH552
16 MHz internal clock, --opt-code-size. All sizes are bytes. IRAM includes
reserved storage. XRAM includes paged storage and the 148-byte USB reservation.
[Raw snapshots, SHA-256 and section changes](resources.json) include both
builds. Rebuilding the original Git archive reproduced all three baseline
HEX hashes. Fresh and incremental refactored builds also matched per variant.

| Variant | Flash before → after | Change | Free of 14,336 | IRAM before → after | Linker stack before → after | XRAM before → after |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| uk-869 | 13,826 → 13,936 | +110 | 400 | 168 → 166 | 88 → 90 | 714 → 714 |
| legacy-868 | 12,440 → 12,577 | +137 | 1,759 | 153 → 151 | 100 → 102 | 658 → 658 |
| rx-433 | 11,279 → 11,384 | +105 | 2,952 | 152 → 150 | 104 → 106 | 628 → 628 |

The .rel section comparison accounts for every linked byte. The entry
module gained 16 bytes for the relocated IRQ reader. The sketch's code
section grew by 132, 162 and 130 bytes respectively, including 41 bytes
of existing bandwidth and hex constants that SDCC placed in CSEG. Its
CONST section shrank by 38, 41 and 41 bytes respectively. UK adds a
three-byte negotiated descriptor suffix. Other modules have unchanged
section sizes. The new dispatch, metadata calls, stream reset, orphan
accounting and token checks are included in these totals. Legacy gained
the outstanding TX and RX token checks already used by UK. SDCC reserved
two fewer direct bytes for the sketch, with one additional bit on legacy
and RX-only within the existing allocation. An inlining experiment grew
the UK build to 14,481 bytes and was rejected.

The longest identified sketch-local direct call chains from loop still
use seven LCALLs on the TX variants and five on RX-only, counting LJMP
tail calls as zero and stopping at external routines. Packet metadata now
uses one additional return address (two bytes) on its own path. These
counts exclude saved registers, library internals and interrupt nesting.
The reported stack space is a linker reservation. Runtime high-water
measurements are outstanding.

## Findings and regression coverage

- **Descriptor confirmation.** On the original UK simulator, the existing
  conformance RX exercise passed with a 1.1 host and failed with a 1.2
  host at verified apply. Effective readback requires RX. The negotiated
  1.2 view now includes the existing tag 21 with bits 7, permitting temporary
  RX and cancellation. Legacy descriptor bytes stay unchanged. Both host
  versions now pass. No new field or operation was introduced.
- **Session ownership.** Reopening USB during a FIFO read reproduced stale
  delivery on the original C simulator. The first new RX token inherited
  a 255-byte packet. The core accounts for and releases orphaned storage at
  disconnect and again after the backend drains, before assigning the next
  input token. The fixture checks one drop and successful subsequent RX.
  Ordinary cancellation still acknowledges separately and completes the
  original token. A pending TX or collision with the active RX token now
  returns BUSY on legacy too.
- **Link integrity.** During extraction SDCC reported a missing IRQ export
  while Arduino CLI returned success. The implementation now lives in the
  platform entry C file. The resource check fails on unresolved globals or
  a missing or zero IRQ symbol. All final maps resolve the IRQ input. The
  RX-only map contains neither a transmitter nor ledger implementation.
- **Wire replay.** The three text files here contain the original C
  simulator exchanges. Lines beginning with `> ` are inputs, including
  local stimuli. [The replay test](../tests/test_wire_baseline.py) compares
  every line without the host encoder. Of 145 output frames, 132 are
  identical. The 13 UK modern descriptor pages report the increased total
  length, with the final page also carrying the confirmation record. The
  traces cover configuration, status, receive, denied and accepted simulated
  TX, acquisition, bad header, CRC, disable, cancellation and completion.
- **Portability.** The C99 mailbox port bypasses serial framing. The three
  stdio targets use the same engine and stream parser with independent
  include paths. Tests cover 64-bit readback and rejection of truncation,
  a 300-byte RX packet with one metadata TLV, an FSK acquisition with no
  packet metadata and a deadline across wrap, and a 300-byte TX-only memory
  sink with immutable settings. The latter has no radio hardware. None of
  the virtual limits apply to the controllers. Tests also send raw
  unadvertised operations, malformed records and stalled/disconnected I/O.

| Suite | Baseline | Refactored |
| --- | ---: | ---: |
| Host regression, Unix sockets enabled | 78 passed | 78 passed |
| Reticulum adapter, offline RNS 1.6.2 environment | 7 passed | 7 passed |
| Existing documented virtual conformance matrix | 7 passed | 7 passed |
| Firmware Python tests with compiled C fixtures and UBSan | 16 passed | 28 passed |
| Simulated low-level SPI/GPIO TX executable | passed | passed |
| Minimal direct-frame C executable | absent | passed |

Run from the repository root with the [build dependencies](../README.md)
installed. The adapter suite requires a separate environment with RNS.
The host daemon suite requires permission to bind local Unix sockets.

```sh
python3 -B -m unittest discover -s tests
python3 -B -m unittest discover -s adapters/reticulum
cd firmware/usb-controller
make test
make test CFLAGS='-fsanitize=undefined -fno-sanitize-recover=all'
for v in uk-869 legacy-868 rx-433; do make build VARIANT="$v"; done
```

The [conformance guide](../../../docs/radioctl-conformance.md) lists the
seven virtual commands. For a rollback comparison use a separate checkout
of the baseline commit and the same toolchain. Run the build loop there.
Compare each new image with
`python3 resources.py build/uk-869/usb_controller.ino.hex --baseline /path/to/old/build/uk-869/resources.json`
and repeat for the other variants.

## Physical validation still required

No device was flashed and no RF was transmitted. On each target check USB
enumeration, CDC segmentation and backpressure, fast close/reopen during
FIFO reads and simultaneous timer/USB interrupts. Measure stack high-water
under those loads. Check pin directions, enable interlock transitions,
reset, clock, SPI BUSY and IRQ sampling with instruments. Verify receive
timing, metadata and cancellation using known packets. On appropriate
test equipment verify the physical RF switch and TX cutoff on both TX
variants, attempt accounting across USB reopen and reboot, timebase,
occupied bandwidth and power. Confirm RX-only hardware stays quiescent.
