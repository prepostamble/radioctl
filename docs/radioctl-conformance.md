# Conformance and validation

The [golden frame vectors](../tests/vectors/radioctl-1.1.json) can be
used by device and host implementers.
They include negotiation, descriptor offsets, packet delivery, readback
and cancellation. Test a serial implementation with fragmented reads,
multiple records in a read, and an oversized or malformed record followed
by a valid marker.

```sh
radioctl conformance --virtual lora --exercise-rx
radioctl conformance --virtual fsk --exercise-rx
radioctl conformance --virtual restricted --exercise-rx
radioctl conformance --virtual oqpsk --exercise-rx
radioctl conformance --virtual uwb --exercise-rx
python3 -m radioctl conformance --virtual abi12-uwb --exercise-rx --profile examples/abi12-uwb-profile.json
python3 -m radioctl conformance --virtual abi12-tx
radioctl conformance --device /dev/ttyACM0 --json
```

Conformance discovery checks descriptors and live status on every
enumerated radio. Optional `--exercise-rx --profile FILE` commits a
configuration, checks both readback views, starts RX, verifies its
effective configuration, and cancels it. It restores prior committed
values if there were any and they differed. When no prior configuration
existed, the exercise can leave its candidate committed while idle.
The tool never performs TX. Run the optional exercise only when the
selected radio is available for use.

The virtual matrix includes the original FSK and LoRa devices and the
[independent exotic PHY and pathological fixtures](radioctl-exotic-phy.md).
The independent fixtures generate raw ABI bytes and feed the production
serial decoder with deterministic fragmented reads. The framed
stdin/stdout interface also supports these models:

```sh
python3 -m radioctl.sim.virtual --model oqpsk
```

The optional 1.2 views are covered by [additional independent fixtures
and compatibility tests](radioctl-migrate-1.2.md#new-fixtures-and-demonstrated-limits).

The regression suite exercises the framed ABI over a Linux PTY and
independent virtual peers. It covers malformed descriptors, unknown
extensions, effective readback, cancellation, stale replies and events,
queue overflow, disconnection and transmission policy. A deterministic
mutation pass targets frame and descriptor parsing.

A device passes a specific tested exchange, not every possible workload.
Before declaring the ABI stable, validate an independent physical
implementation and verify RF operation, USB timing under load and
device restart behavior on the intended hardware.
