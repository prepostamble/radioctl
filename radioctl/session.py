"""Public device session. Drivers provide framed transports, not radio-specific APIs."""

from collections import deque
from dataclasses import dataclass
import struct
import time
from types import MappingProxyType

from .abi import (DEVICE, VERSION, MAX_DESCRIPTOR, MAX_RADIOS, EventCode, Frame, Incompatible,
                  Kind, Metadata, Observation, Op, Outcome, ProtocolError, Reply, State, metadata, tlvs)
from .capabilities import Configuration, ConfigurationError, read_descriptor
from .extensions12 import HELLO_MINOR_DETAIL, RADIO_OPS
from .registry import operation_name
from .tx_policy import ARM_REQUEST, DETAIL_RETRY_MS, AirtimeStatus


class Rejected(OSError):
    CODES = {
        Reply.INVALID: ("invalid_request", "Device rejected the request"),
        Reply.UNSUPPORTED: ("unsupported_operation", "Device does not support this operation"),
        Reply.BUSY: ("resource_busy", "Radio is busy. Finish or cancel the active operation first"),
        Reply.DISABLED: ("hardware_disabled", "Radio is hardware-disabled. Check the enable input"),
        Reply.POLICY: ("firmware_policy", "Device firmware does not permit this operation with current settings"),
        Reply.WAIT: ("quiet_interval", "Device is still enforcing its TX quiet interval"),
        Reply.FAULT: ("device_fault", "Device reported a hardware fault. Read radioctl status"),
        Reply.STATE: ("invalid_state", "Operation is unavailable in the current radio state"),
        Reply.PARAMETER: ("unsupported_parameter", "Device does not support this parameter"),
        Reply.RANGE: ("out_of_range", "Device rejected a parameter value outside its limits"),
        Reply.COMBINATION: ("invalid_combination", "Device rejected this parameter combination"),
        Reply.CONFLICT: ("resource_conflict", "Another radio is using the shared hardware resource"),
    }

    def __init__(self, status, op, radio, data=b""):
        self.status, self.op, self.radio = status, op, radio
        self.minimum_minor = None
        self.code, description = self.CODES.get(status, ("device_rejection", "Device rejected the request"))
        self.details = {"status": status, "operation": operation_name(op), "radio": radio}
        if data:
            self.details["raw_detail"] = data.hex()
            items = tuple(tlvs(data))
            records = dict(items)
            if op == Op.HELLO and status == Reply.UNSUPPORTED:
                requirements = [value for tag, value in items if tag == HELLO_MINOR_DETAIL]
                if requirements:
                    if len(requirements) != 1 or len(requirements[0]) != 1:
                        raise ProtocolError("Malformed HELLO minor requirement")
                    self.minimum_minor = requirements[0][0]
            if len(records.get(1, b"")) == 1:
                self.details["parameter_id"] = records[1][0]
            for tag, name in ((2, "minimum"), (3, "maximum")):
                if len(records.get(tag, b"")) == 4:
                    self.details[name] = struct.unpack("<I", records[tag])[0]
            if op == Op.TX and status == Reply.WAIT and DETAIL_RETRY_MS in records:
                delays = [raw for tag, raw in items if tag == DETAIL_RETRY_MS]
                if len(delays) != 1 or len(delays[0]) != 4:
                    raise ProtocolError("Invalid TX retry delay")
                retry, = struct.unpack("<I", delays[0])
                if not 0 < retry < 1 << 31:
                    raise ProtocolError("Invalid TX retry delay")
                self.code = "airtime_deferred"
                self.details["retry_ms"] = retry
                description = f"Firmware deferred TX for at least {retry} ms"
        detail = f" for parameter {self.details['parameter_id']}" if "parameter_id" in self.details else ""
        super().__init__(f"{description}{detail} ({operation_name(op)})")


@dataclass(frozen=True)
class Packet:
    radio: int
    token: int
    payload: bytes
    metadata: dict
    configuration: Configuration | None = None


@dataclass(frozen=True)
class ObservationEvent:
    radio: int
    token: int
    flags: Observation
    metadata: dict
    configuration: Configuration | None = None


@dataclass(frozen=True)
class Completion:
    radio: int
    token: int
    outcome: int
    metadata: dict
    configuration: Configuration | None = None


@dataclass(frozen=True)
class ExtensionEvent:
    radio: int
    token: int
    code: int
    payload: bytes


@dataclass(frozen=True)
class Status:
    state: State
    metadata: dict

    @property
    def unavailable_operations(self):
        return frozenset(self.metadata.get(Metadata.UNAVAILABLE_OPERATIONS, ()))


@dataclass(frozen=True)
class ConfigurationSnapshot:
    identifier: int
    configuration: Configuration


@dataclass
class Operation:
    radio: int
    code: int
    configuration: Configuration | None
    identifier: int | None
    observed: bool = False


class Session:
    """One owning session per transport. Read and request from one thread."""

    def __init__(self, transport, *, max_minor=VERSION[1]):
        if type(max_minor) is not int or not 0 <= max_minor <= VERSION[1]:
            raise ValueError("Unsupported host ABI minor")
        self.transport = transport
        self.max_minor = max_minor
        self.events = deque()
        self.token = 0
        self.radios = ()
        self.descriptors = ()
        self.identity = ""
        self.version = None
        self._operations = {}
        self.failed = False

    def _next_token(self):
        queued = {event.token for event in self.events}
        for _ in range(255):
            self.token = self.token % 255 + 1
            if self.token not in self._operations and self.token not in queued:
                return self.token
        raise OSError("All request tokens are in use")

    def _request(self, op, radio, data=b"", timeout=2, operation=None):
        if self.failed:
            raise OSError("Radio session lost; reopen the transport")
        if self.radios and radio != DEVICE and len(data) > self.radios[radio].capabilities.max_request:
            raise ConfigurationError("request_too_large", "Request exceeds the device's advertised frame limit",
                                     requested=len(data), permitted=self.radios[radio].capabilities.max_request)
        token = self._next_token()
        if operation is not None:
            self._operations[token] = operation
        end = time.monotonic() + timeout
        try:
            self.transport.send(Frame(Kind.REQUEST, token, op, radio, data))
            while time.monotonic() < end:
                frame = self.transport.receive(end)
                if frame is None:
                    break
                if frame.kind == Kind.EVENT:
                    self._queue(frame)
                    continue
                if (frame.kind, frame.token, frame.code, frame.radio) != (Kind.REPLY, token, op, radio):
                    raise ProtocolError("Unexpected response identifier")
                if not frame.body:
                    raise ProtocolError("Response has no result code")
                if frame.body[0] != Reply.OK:
                    if operation is not None and operation.observed:
                        raise ProtocolError("Device emitted events for a rejected operation")
                    raise Rejected(frame.body[0], op, radio, frame.body[1:])
                return token, frame.body[1:]
            raise TimeoutError(f"Radio request {operation_name(op)} timed out")
        except Rejected:
            if operation is not None:
                self._operations.pop(token, None)
            raise
        except OSError:
            self.failed = True
            raise

    def negotiate(self):
        if self.failed:
            raise ProtocolError("Radio session lost; reopen the transport")
        try:
            return self._negotiate()
        except OSError:
            self.failed = True
            raise

    def _negotiate(self):
        if self.version is not None:
            return self.radios
        upgraded = False
        try:
            _, info = self._request(Op.HELLO, DEVICE, bytes((VERSION[0],)))
        except Rejected as error:
            if error.status != Reply.UNSUPPORTED:
                raise
            if error.minimum_minor != 2 or self.max_minor < 2:
                message = (f"Device requires ABI {VERSION[0]}.{error.minimum_minor}" if error.minimum_minor
                           else f"Device does not implement wire ABI major {VERSION[0]}")
                raise Incompatible(message) from error
            info = self._hello12()
            upgraded = True
        identity = self._validate_hello(info, upgraded=upgraded)
        descriptors, raw_descriptors = [], []
        for index in range(info[2]):
            descriptor, raw = self._descriptor(index, info[1])
            if descriptor.upgrade_minor and index:
                raise ProtocolError("Only radio zero can advertise an ABI upgrade")
            if index == 0 and descriptor.upgrade_minor and self.max_minor >= 2:
                prior = info
                info = self._hello12()
                if self._validate_hello(info, upgraded=True) != identity or info[2:5] != prior[2:5]:
                    raise ProtocolError("Device identity or radio count changed across ABI negotiation")
                descriptor, raw = self._descriptor(0, info[1])
            descriptors.append(descriptor)
            raw_descriptors.append(raw)
        self.identity = identity
        self.firmware_version = tuple(info[3:5])
        self.version = tuple(info[:2])
        self.descriptors = tuple(raw_descriptors)
        self.radios = tuple(Radio(self, index, caps) for index, caps in enumerate(descriptors))
        self.events = deque(self._decode_event(frame) for frame in self.events)
        return self.radios

    def _hello12(self):
        try:
            _, info = self._request(Op.HELLO, DEVICE, bytes((VERSION[0], 2)))
        except Rejected as error:
            raise Incompatible("Device rejected its advertised ABI 1.2 negotiation") from error
        return info

    def _validate_hello(self, info, *, upgraded):
        if len(info) < 6 or (info[1] >= 1 and len(info) > 260) or not 1 <= info[2] <= MAX_RADIOS:
            raise ProtocolError("Invalid HELLO identity or radio count")
        if info[0] != VERSION[0]:
            raise Incompatible(f"Device returned wire ABI major {info[0]}, expected {VERSION[0]}")
        if (upgraded and info[1] != 2) or (not upgraded and info[1] > min(self.max_minor, 1)):
            raise Incompatible("Device returned an unnegotiated ABI minor")
        try:
            identity = info[5:].decode("utf-8")
        except UnicodeError as error:
            raise ProtocolError("Invalid device identity") from error
        if not identity.isprintable():
            raise ProtocolError("Invalid device identity")
        return identity

    def _descriptor(self, index, minor):
        descriptor = bytearray()
        total = None
        while total is None or len(descriptor) < total:
            try:
                _, result = self._request(Op.DESCRIPTOR, index, struct.pack("<H", len(descriptor)))
            except Rejected as error:
                raise ProtocolError(f"Device rejected advertised descriptor {index} at offset {len(descriptor)}") from error
            if len(result) < 3:
                raise ProtocolError("Empty descriptor chunk")
            size = struct.unpack_from("<H", result)[0]
            if not size <= MAX_DESCRIPTOR or (total is not None and total != size):
                raise ProtocolError("Invalid or changing descriptor length")
            total = size
            descriptor.extend(result[2:])
            if len(descriptor) > total:
                raise ProtocolError("Descriptor exceeded its declared length")
        raw = bytes(descriptor)
        return read_descriptor(raw, minor=minor), raw

    def _queue(self, frame):
        if len(self.events) == 256:
            raise ProtocolError("Host event queue is full")
        self.events.append(self._decode_event(frame) if self.version is not None else frame)

    def _decode_event(self, frame):
        if not 0 <= frame.radio < len(self.radios):
            raise ProtocolError("Event references an unknown radio")
        if not 1 <= frame.code < 240:
            raise ProtocolError("Event uses a reserved code")
        identity = frame.radio, frame.token
        body = frame.body
        operation = self._operations.get(frame.token)
        if frame.token and (operation is None or operation.radio != frame.radio):
            raise ProtocolError("Stale or misrouted operation event")
        if operation is not None:
            operation.observed = True
        if frame.code == EventCode.PACKET:
            if not frame.token:
                raise ProtocolError("Packet event requires an operation token")
            if len(body) < 3:
                raise ProtocolError("Truncated packet record")
            length, meta = struct.unpack_from("<HB", body)
            caps = self.radios[frame.radio].capabilities
            fmt = caps.packet_format(operation.configuration, operation.code)
            maximum = fmt.interface_max if fmt else caps.max_rx
            if (len(body) != 3 + meta + length or length > maximum
                    or (self.version[1] >= 2 and operation.code == Op.TX)):
                raise ProtocolError("Invalid packet length")
            record = metadata(body[3:3 + meta])
            return Packet(*identity, body[3 + meta:], record, self._event_configuration(operation, record))
        if frame.code == EventCode.OBSERVATION:
            if len(body) < 2:
                raise ProtocolError("Truncated observation")
            record = metadata(body[2:])
            return ObservationEvent(*identity, Observation(struct.unpack_from("<H", body)[0]), record,
                                    self._event_configuration(operation, record))
        if frame.code == EventCode.COMPLETE:
            if not body or not frame.token:
                raise ProtocolError("Invalid completion")
            record = metadata(body[1:])
            result = Completion(*identity, body[0], record, self._event_configuration(operation, record))
            self._operations.pop(frame.token)
            return result
        return ExtensionEvent(*identity, frame.code, body)

    @staticmethod
    def _event_configuration(operation, record):
        if operation is None:
            return None
        identifier = record.get(Metadata.CONFIG_ID)
        if identifier is not None:
            if operation.identifier is not None and identifier != operation.identifier:
                raise ProtocolError("Event reports a stale configuration identifier")
            operation.identifier = identifier
        return operation.configuration

    def next_event(self, timeout=None):
        if self.version is None:
            raise ProtocolError("Negotiate the device before reading events")
        if self.failed:
            raise OSError("Radio session lost; reopen the transport")
        if self.events:
            return self.events.popleft()
        try:
            frame = self.transport.receive(time.monotonic() + timeout if timeout is not None else float("inf"))
            if frame is None:
                return None
            if frame.kind != Kind.EVENT:
                raise ProtocolError("Unexpected response outside a request")
            return self._decode_event(frame)
        except OSError:
            self.failed = True
            raise

    def wait_completion(self, radio, token, timeout=2):
        end = time.monotonic() + timeout
        deferred = deque()
        try:
            while (remaining := end - time.monotonic()) > 0:
                event = self.next_event(remaining)
                if event is None:
                    break
                if isinstance(event, Completion) and (event.radio, event.token) == (radio, token):
                    return event
                deferred.append(event)
                if len(deferred) >= 256:
                    self.failed = True
                    raise ProtocolError("Host event queue overflow while waiting for completion")
            raise TimeoutError("Timed out waiting for operation completion")
        finally:
            self.events.extendleft(reversed(deferred))

    @property
    def discarded_frames(self):
        return getattr(getattr(self.transport, "decoder", None), "invalid_frames", 0)


class Radio:
    def __init__(self, session, index, capabilities):
        self.session = session
        self.index = index
        self.capabilities = capabilities
        self.configuration = capabilities.immutable
        self.configuration_id = None

    def configure(self, config):
        self.capabilities.encode_arguments(Op.CONFIGURE, {})
        encoded = self.capabilities.encode_configuration(config)
        _, body = self.session._request(Op.CONFIGURE, self.index, encoded)
        if len(body) != 1:
            self.session.failed = True
            raise ProtocolError("Configuration reply has no configuration identifier")
        self.configuration = Configuration(config.family, MappingProxyType(dict(config.fields)))
        self.configuration_id = body[0]
        return body[0]

    def prepare_configuration(self, config):
        if self.capabilities.immutable is None:
            return self.configure(config)
        self.capabilities.encode_configuration(config)
        return self.configuration_id

    def read_configuration(self, effective=False):
        self.capabilities.encode_arguments(Op.READ_CONFIG, {})
        if not self.capabilities.supports_readback(effective):
            raise ConfigurationError("readback_unsupported", "Device does not advertise this configuration view",
                                     view="effective" if effective else "committed")
        _, body = self.session._request(Op.READ_CONFIG, self.index, bytes((int(effective),)))
        if body == b"\x00":
            if not effective:
                self.configuration = self.capabilities.immutable
                self.configuration_id = None
            return None
        if len(body) < 3 or body[0] != 1:
            self.session.failed = True
            raise ProtocolError("Malformed configuration readback")
        try:
            config = self.capabilities.decode_configuration(body[2:])
        except ProtocolError:
            self.session.failed = True
            raise
        if not effective:
            self.configuration = config
            self.configuration_id = body[1]
        return ConfigurationSnapshot(body[1], config)

    def apply_configuration(self, config, *, timeout=5, rx_arguments=None):
        """Commit, verify device readback, and verify effective hardware without TX."""
        if not self.capabilities.supports_readback(effective=True):
            raise ConfigurationError("readback_unsupported", "Device cannot verify effective hardware configuration")
        self.capabilities.encode_configuration(config)
        state = self.status()
        if state.state not in (State.IDLE, State.SLEEPING):
            raise ConfigurationError("invalid_state", f"Configuration apply requires a quiescent radio, found {state.state.name}",
                                     state=state.state.name)
        if Op.CONFIGURE in state.unavailable_operations:
            raise ConfigurationError("unavailable_operation", "Configuration is currently unavailable",
                                     operation="configure")
        if self.capabilities.immutable is not None:
            snapshot = self.read_configuration(effective=True)
            if snapshot is not None and snapshot.configuration == config:
                return snapshot
            raise ConfigurationError("unconfirmed", "Device has not verified its immutable configuration")
        identifier = self.configure(config)
        expected = ConfigurationSnapshot(identifier, self.configuration)
        if self.read_configuration() != expected:
            raise ProtocolError("Committed configuration differs from the requested values")
        snapshot = self.read_configuration(effective=True)
        if snapshot == expected:
            return snapshot
        if not self.capabilities.readback & 4:
            raise ConfigurationError("unconfirmed", "Device committed the configuration but could not confirm it in hardware")
        if rx_arguments is None:
            from .configuration import resolve_fields
            rx_arguments = resolve_fields(self.capabilities.operations[Op.RX], {}, 1, Op.RX)
        token = self.operate(Op.RX, rx_arguments)
        try:
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                snapshot = self.read_configuration(effective=True)
                if snapshot is not None:
                    if snapshot != expected:
                        raise ProtocolError("Effective configuration differs from the requested values")
                    return snapshot
                state = self.status().state
                if state in (State.DISABLED, State.FAULT, State.IDLE):
                    raise ConfigurationError("unconfirmed", f"Committed but hardware did not apply configuration ({state.name})",
                                             state=state.name)
                time.sleep(0.025)
            raise TimeoutError("Committed configuration but timed out verifying effective hardware")
        finally:
            if not self.session.failed:
                if token in self.session._operations:
                    try:
                        self.cancel(token)
                    except Rejected:
                        if token in self.session._operations:
                            raise
                self.session.wait_completion(self.index, token)

    def operate(self, operation, arguments):
        self.capabilities.require_operation(operation)
        if operation == Op.ACQUIRE:
            if self.configuration is None:
                raise ValueError("Configure the radio before acquiring")
            return self.acquire(self.configuration, arguments)
        encoded = self.capabilities.encode_arguments(operation, arguments)
        if operation == Op.RX:
            if self.configuration is None and self.capabilities.minor == 2:
                raise ConfigurationError("configuration_unavailable", "Configure the radio before receiving")
            if self.configuration is not None:
                self.capabilities.encode_configuration(self.configuration, Op.RX)
        tracking = Operation(self.index, operation, self.configuration, self.configuration_id)
        return self.session._request(operation, self.index, encoded, operation=tracking)[0]

    def receive(self):
        return self.operate(Op.RX, {})

    def acquire(self, config, arguments):
        """Submit configuration and acquisition together, so one USB request starts the visit."""
        settings = self.capabilities.encode_arguments(Op.ACQUIRE, arguments)
        phy = self.capabilities.encode_configuration(config, Op.ACQUIRE)
        frozen = Configuration(config.family, MappingProxyType(dict(config.fields)))
        return self.session._request(Op.ACQUIRE, self.index, phy + settings,
                                     operation=Operation(self.index, Op.ACQUIRE, frozen, None))[0]

    def transmit(self, payload):
        self.capabilities.validate_tx(self.configuration, payload)
        return self.session._request(Op.TX, self.index, bytes(payload),
                                     operation=Operation(self.index, Op.TX, self.configuration, self.configuration_id))[0]

    def tx_policy(self, length=None, *, arm=False):
        """Query firmware availability for one packet or explicitly latch its operating gate."""
        self.capabilities.require_operation(Op.TX_POLICY)
        if arm and length is not None:
            raise ValueError("An arm request does not take a packet length")
        length = self.capabilities.max_tx if length is None else length
        if not 1 <= length <= min(self.capabilities.max_tx, 255):
            raise ValueError("Packet length is outside the advertised TX limit")
        _, raw = self.session._request(Op.TX_POLICY, self.index, ARM_REQUEST if arm else bytes((length,)))
        return AirtimeStatus.decode(raw, self.capabilities.tx_airtime)

    def cancel(self, token):
        self.capabilities.encode_arguments(Op.CANCEL, {})
        self.session._request(Op.CANCEL, self.index, bytes((token,)))

    def sleep(self):
        self.capabilities.encode_arguments(Op.SLEEP, {})
        self.session._request(Op.SLEEP, self.index)

    def status(self):
        self.capabilities.encode_arguments(Op.STATUS, {})
        _, body = self.session._request(Op.STATUS, self.index)
        return self._decode_status(body)

    def _decode_status(self, body):
        if not body:
            raise ProtocolError("Truncated radio status")
        try:
            state = State(body[0])
        except ValueError as error:
            raise ProtocolError("Invalid radio state") from error
        status = Status(state, metadata(body[1:]))
        unavailable = status.metadata.get(Metadata.UNAVAILABLE_OPERATIONS, ())
        if (status.unavailable_operations - self.capabilities.operations.keys()
                or len(status.unavailable_operations) != len(unavailable)):
            self.session.failed = True
            raise ProtocolError("Invalid unavailable-operation metadata")
        return status

    def diagnostics(self, operation):
        self.capabilities.encode_arguments(operation, {})
        _, body = self.session._request(operation, self.index)
        return metadata(body)
