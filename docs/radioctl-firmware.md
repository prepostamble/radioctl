# Build firmware for the radioctl ABI

The host discovers your radio's identity, packet limits, settings and
operations through the ABI. You can implement it on another microcontroller
or radio by providing a compatible serial endpoint, a capability descriptor
and handlers that enforce the advertised contract. The
[wire ABI](radioctl-abi.md) and [descriptor format](radioctl-descriptors.md)
are the protocol references.

To reuse the C implementation, start with the
[portable firmware porting guide](../firmware/usb-controller/PORTING.md).
Its minimal example works with a C99 compiler and no USB or radio SDK.

Start with one receive-only radio, one modulation and one outstanding RX
operation. The example below uses ABI 1.1. Follow the
[ABI 1.2 negotiation rules](radioctl-abi-1.2.md#negotiation) if your device
needs features such as 64-bit frequencies or TX-only operation.

## 1. Generate the device descriptor

From the repository root, compile the
[minimal receive-only declaration](../examples/minimal-radio.json).
Use `radioctl-compile-descriptor` from the Debian package or a source
installation.

```sh
mkdir -p build
radioctl-compile-descriptor examples/minimal-radio.json \
  --header build/radioctl_descriptor.h \
  --binary build/radioctl_descriptor.bin \
  --markdown build/radioctl_descriptor.md
```

The header provides `radioctl_descriptor[]`, `RADIOCTL_DESCRIPTOR_SIZE`
and constants for the advertised limits. Include the header in your
firmware and serve the bytes directly from ROM. Override
`RADIOCTL_DESCRIPTOR_ROM` when your compiler needs a memory-specific
qualifier. The binary is suitable for descriptor tests, and the Markdown
summarizes what the host will see.

Edit a copy of the declaration to match your hardware. The family field
order defines the order of configuration words on the wire. Advertise
only operations that have working handlers, and set packet and request
limits that fit your actual buffers. The firmware must validate every
request independently of the host. Use the
[identifier registry](radioctl-registry.md) for standard fields and units.

## 2. Bring up the serial endpoint

Expose a serial port, such as USB CDC ACM. The Linux client uses raw
115200 and asserts DTR and RTS. Decode lines starting with `@`, followed
by two ASCII hex digits per byte, and ending with LF or CRLF. The four
binary header bytes are kind, token, code and scope, in that order.
Encode multi-byte body values explicitly in little-endian order.

Use a bounded parser that can handle split lines, multiple lines per read,
bad hex, and a fresh `@` after an incomplete line. Keep USB servicing
responsive while the radio is active. Replies echo the request token,
operation code and scope, then carry a result byte followed by any
operation-specific data.

Bring up these handlers before enabling the receiver.

| Request | What the firmware does |
| --- | --- |
| `HELLO` | On device scope 255, select the supported ABI and return the radio count, firmware version and device identity. The first ABI 1.x probe has body `01`. |
| `DESCRIPTOR` | On radio scope 0 for a single-radio device, return the total descriptor length and a nonempty ROM slice starting at the requested offset. Keep the bytes unchanged within the negotiated view. |
| `STATUS` | Return the real radio state and any supported status metadata. |

The base specification includes a complete
[HELLO request and reply](radioctl-abi.md#frame-and-transport) you can use
to check your encoder.

## 3. Implement continuous receive

1. **Configure.** Validate the family, request length, each parameter and
   current hardware availability. Commit the candidate atomically and
   return its configuration ID. For `READ_CONFIG`, report the committed
   values for view 0 and the confirmed hardware values for view 1. Return
   absent when the requested view has no known configuration.
2. **Start RX.** Apply the committed settings, accept the RX request and
   hold its token for the life of the operation. Report RX through
   `STATUS` once the hardware is ready.
3. **Deliver packets.** Emit one `PACKET` event per received payload under
   the RX token. Include the little-endian payload length, metadata length,
   metadata TLVs and payload. Attach the matching configuration ID when
   known. Bound the queue and report dropped packets if your device
   advertises a drop counter.
4. **Cancel and recover.** Match `CANCEL` to the active RX token. Send one
   terminal completion after the operation's final packet and hardware
   cleanup. On host disconnect, release RX and clear queued ownership
   before accepting commands from a new session.

Keep wire encoding separate from the hardware driver. Static packet
buffers and a radio state machine are enough for the minimal example.
Keep time-critical IRQ, RF switch, watchdog and hardware interlock handling
on the device. Add TX after receive and recovery work, and enforce the
device's transmit policy in firmware before RF can start.
[Ownership and operation rules](radioctl-abi.md#ownership-and-correlation) ·
[Optional TX policy](radioctl-abi-1.2.md#optional-tx-airtime-policy-extension)

## 4. Build the reference firmware

The [USB Controller Firmware](../firmware/usb-controller/README.md)
implements the serial endpoint and descriptor on a CH552 connected to
an SX126x. Install Arduino CLI and the CH55xDuino core version listed
in its build instructions. From the repository root, build the
receive-only reference image and run the host-side simulated firmware tests.

```sh
make -C firmware/usb-controller VARIANT=rx-433
make -C firmware/usb-controller test CFLAGS='-fsanitize=undefined -fno-sanitize-recover=all'
```

The target build writes
`firmware/usb-controller/build/rx-433/usb_controller.ino.hex` and
`resources.json`. The target uses the
[reference wiring](../firmware/usb-controller/targets/controller/board.h). For a different
board, keep the wire ABI and adapt the pin mapping, clock, radio driver
and hardware policy to your design.

## 5. Check the firmware with radioctl

First use the [golden frame vectors](../tests/vectors/radioctl-1.1.json)
to test encoding, descriptor offsets and token handling. Exercise malformed
serial input, rejected configurations and cancellation in unit tests. The
host's own virtual smoke test is available before connecting a device.

```sh
radioctl conformance --virtual lora --exercise-rx
```

With your firmware running, list devices and substitute its path in the
following commands.

```sh
radioctl list
radioctl capabilities --device /dev/ttyACM0
radioctl conformance --device /dev/ttyACM0
```

For a device that supports committed and effective readback, add
`--exercise-rx` to the conformance command. The exercise applies a
configuration, enters RX, verifies the active settings and cancels.
It restores a previous committed configuration if one existed. Otherwise
the tested configuration can remain committed while the radio is idle.
Add `--profile FILE` if the device lacks usable defaults or you want to
validate a particular configuration.
[Conformance guide](radioctl-conformance.md)

Finally, listen for a known packet from a matching sender and check
the payload, configuration ID and any advertised metadata. Verify
cancellation, USB reconnect, and recovery on the target. Discovery and
software tests establish the host exchange. A controlled packet test
establishes whether RF reception works.
