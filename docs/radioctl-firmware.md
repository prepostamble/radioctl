# Implement a radioctl device

This is an integration guide. The [wire ABI](radioctl-abi.md) and
[descriptor format](radioctl-descriptors.md) define the requirements.

A minimal receive-only implementation can use one radio, one modulation,
one configuration structure and one outstanding receive token. Use static
packet and serial buffers. The device can ship with no vendor extensions,
no scheduler, no TX, and no runtime descriptor parser.

1. Compile [the minimal example declaration](../examples/minimal-radio.json)
   with `radioctl-compile-descriptor`. Store the generated
   immutable bytes in ROM. Independently enforce the same limits when
   validating the configuration words.
2. Implement a bounded frame receiver. Dispatch HELLO on scope 255.
   Return descriptor bytes from the requested offset on scope 0. Serve
   STATUS from the device's real state.
3. Validate and commit a candidate CONFIGURE atomically in application
   memory, then return its ID. Apply the values before entering RX. If
   supporting readback, report the committed and effective views separately.
4. On RX, save the request token until terminal completion and receive
   while the hardware allows it. Emit packet/observation frames using
   that token and the matching configuration ID. Report faults and
   loss explicitly. CANCEL takes the device to a safe state and completes
   the RX token.
5. Clear ownership after disconnect. Restart only after a new request
   when the hardware allows it. Read-only discovery and configuration
   work should only touch the host link and permitted radio settings.

An illustrative dispatcher, with board-specific functions supplied by the
implementer:

```text
on HELLO(major):
    reply identity, selected major, implemented minor, radio count, firmware
on DESCRIPTOR(offset):
    bounds-check offset
    reply total length and a bounded ROM slice
on CONFIGURE(words):
    validate complete candidate and current ownership
    commit candidate
    reply committed identifier
on RX(token):
    reserve token, program receiver, report activation
on receive completion IRQ:
    queue payload and available metadata under active token
on CANCEL(token), fault, or disconnect:
    release radio safely and retire the owned token
```

Separate binary encoding from the hardware driver. In C, append each
integer with explicit little-endian byte operations. Limit work per USB
service tick and keep timing-critical transitions on the device. Store
descriptive parameter strings only for vendor extensions that need them.
Acquisition handoff, IRQ ordering, hardware interlocks, watchdogs and
airtime limits stay under firmware control.

Use the [conformance guide](radioctl-conformance.md) for byte-level and
functional checks. Treat successful virtual or simulator tests as software
evidence before controlled hardware validation.
