# Python API

`radioctl.API_VERSION` describes the public Python API independently of the
wire and firmware versions. The API uses the descriptor and configuration
schema returned by the selected radio. Applications may pass an arbitrary
framed transport implementing `send(Frame)` and `receive(deadline)`.
The deadline is monotonic, and `None` denotes no complete frame by the
deadline. A transport interruption raises an exception.

```python
from radioctl import Profile, Session, validate_profile
from radioctl.transport import serial_frames

with serial_frames("/dev/ttyACM0") as transport:
    device = Session(transport)
    radio = device.negotiate()[0]
    profile = Profile.load("examples/lora-rx.json")
    request = validate_profile(profile, radio, status=radio.status())
    snapshot = radio.apply_configuration(request.configuration)
    print(snapshot.identifier, snapshot.configuration)
```

`discover` and `probe` inspect endpoints without starting radio operations.
`Radio.configure` commits canonical words and returns an ID.
`Radio.read_configuration(effective=False)` returns a committed snapshot
if supported. `apply_configuration` additionally verifies actual hardware
readback and returns the verified snapshot. With advertised support it
can briefly start RX to verify effective settings, then cancels it. A failed
verification can leave a committed candidate. Read status and both
configuration views to decide how to recover.

For ABI 1.2, `Session.max_minor` bounds the negotiation and the default
allows 1.2. `Capabilities.supports_readback(effective=True)` distinguishes
an advertised effective view from a committed-only contract.
`Capabilities.immutable` exposes a fixed descriptor configuration.
`Radio.prepare_configuration` commits mutable settings or validates the
immutable settings without a request. `Capabilities.packet_format` reports
the selected interface, application and physical limits for an operation.
Configuration field ID 1 always means exact integer Hz, including a
negotiated eight-byte word. [ABI 1.2 record definitions](radioctl-abi-1.2.md)

`receive`, `acquire`, and explicit `transmit` return a token.
`Session.next_event` returns typed packet, observation and completion
objects. Cancel by token, then use `wait_completion` before reusing
hardware resources. A single owner calls the session API from one
thread. The underlying device may own operations on multiple radios
simultaneously, subject to its shared-resource rules.

Packet and observation objects include immutable configuration context
when it is known, even when a device omits the optional configuration ID.
Payloads are byte strings. Unknown metadata remain bytes. A transport,
protocol or queue failure invalidates the affected session. Open and
negotiate a new session before issuing any further requests. A TX timeout
requires checking the device or the RF result before another explicit
send.

`ConfigurationError.code` and `.details` explain local validation issues.
`Rejected.status`, `.code` and `.details` expose the underlying device
response. `Incompatible` identifies major or mandatory-feature
mismatches. See the [wire ABI](radioctl-abi.md) for exact result semantics.
