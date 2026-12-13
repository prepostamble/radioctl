"""Virtual radios implementing the same wire ABI as physical devices."""

from collections import deque
from dataclasses import dataclass
import struct
from uuid import UUID

from radioctl.abi import (DEVICE, EventCode, Frame, Kind, Metadata, Observation, Op,
                          Outcome, Reply, State, metadata_bytes, tlv)
from radioctl.capabilities import Configuration, ConfigurationError, Field, make_descriptor, read_descriptor

FSK = 2
FSK_FIELDS = (Field(1, (433000000, 435000000), True),
              Field(20, (9600, 19200, 38400)), Field(21, (2000, 50000), True))
OPS = {Op.CONFIGURE: (), Op.RX: (), Op.ACQUIRE: (Field(1, (1, 2000), True),),
       Op.TX: (), Op.CANCEL: (), Op.STATUS: ()}
FSK_METADATA = (Metadata.FREQUENCY_ERROR_HZ, Metadata.CONFIG_ID)
DETECT = Observation.CAD_DONE | Observation.ACTIVITY
DESCRIPTOR = make_descriptor("Virtual FSK", 512, 128, {FSK: FSK_FIELDS}, OPS, FSK_METADATA, DETECT)
VENDOR = UUID("d85ddf5d-27ac-4ae4-8ab4-e7c1c8b11f28")


@dataclass(frozen=True)
class Model:
    name: str
    descriptors: tuple[bytes, ...]
    minor: int = 1


def extended_fsk():
    fields = (
        Field(1, (433000000, 435000000), True, step=5000, default=434500000),
        Field(20, (9600, 19200, 38400), default=19200),
        Field(21, (2000, 50000), True, default=12000),
        Field(22, (0, 0xffffffff), True, kind=1, default=0, step=3, bounds=(0xfffffff4, 12)),
        Field(128, (0, 1), kind=2, default=0, vendor=VENDOR, key="pilot",
              help="Enable the manufacturer's optional pilot mode"),
        Field(129, (0, 2000), True, unit=1, step=100, default=0, requires=(128, 1),
              vendor=VENDOR, key="pilot-offset", help="Offset of the optional pilot tone"),
        Field(130, (2,), default=2, read_only=True, vendor=VENDOR, key="front-end",
              help="Installed front-end path"),
    )
    ops = {**OPS, Op.READ_CONFIG: (), Op.SLEEP: (), 128: ()}
    descriptor = make_descriptor("Shared FSK", 512, 128, {FSK: fields}, ops,
                                 (*FSK_METADATA, Metadata.UNAVAILABLE_OPERATIONS), DETECT,
                                 resource_group=1, max_request=256, required=(1, 2, 3),
                                 extensions=((VENDOR, 0, struct.pack("<BH", 128, 1)),
                                             (VENDOR, 42, b"pilot-schema-1")))
    return Model("Virtual shared FSK", (descriptor, descriptor))


def lora(restricted=False, *, scanning=False):
    fields = (
        Field(1, (863000000, 870000000), True, default=868100000),
        Field(2, (62500, 125000, 250000), default=125000), Field(3, (7, 12), True, default=7),
        Field(4, (5, 8), True, default=5), Field(5, (0, 255), True, default=18),
        Field(6, (4, 65535), True, default=8),
    )
    operations = {Op.CONFIGURE: (), Op.RX: (), Op.CANCEL: (), Op.STATUS: (), Op.READ_CONFIG: ()}
    fixed = None
    if restricted:
        operations[Op.TX] = ()
        fixed = Configuration(1, {field.id: field.default for field in fields})
    if scanning:
        operations[Op.ACQUIRE] = (Field(1, (1, 60000), True, default=250),
                                  Field(2, (1, 2, 4, 8, 16), default=2),
                                  Field(3, (0, 255), True, default=22),
                                  Field(4, (0, 255), True, default=10))
    name = "Virtual restricted LoRa" if restricted else "Virtual RX-only LoRa"
    descriptor = make_descriptor(name, 255, 16 if restricted else 0, {1: fields}, operations,
                                 (Metadata.CONFIG_ID,), DETECT if scanning else 0, tx_fixed=fixed,
                                 tx_limits=(10000, 0) if restricted else None,
                                 physical_families={1: (Field(1, (850000000, 930000000), True),)})
    return Model(name, (descriptor,))


def models():
    return {"legacy": Model("Virtual FSK device", (DESCRIPTOR, DESCRIPTOR), minor=0),
            "fsk": extended_fsk(), "lora": lora(), "restricted": lora(True),
            "lora-scan": lora(scanning=True)}


class VirtualDevice:
    def __init__(self, descriptor=None, *, model="legacy"):
        self.model = models()[model] if isinstance(model, str) else model
        if descriptor is not None:
            self.model = Model(self.model.name, (descriptor,) * len(self.model.descriptors), self.model.minor)
        self.configuration = {}
        self.operations = {}
        self.sleeping = set()
        self.id = 0
        self.transmitted = []
        self.next_payload = b"\x00virtual FSK\xff"
        self._caps = {}
        self.tx_allowed = False

    def caps(self, index):
        if index not in self._caps:
            self._caps[index] = read_descriptor(self.model.descriptors[index], minor=self.model.minor)
        return self._caps[index]

    def conflict(self, index):
        group = self.caps(index).resource_group
        return group is not None and any(other != index and self.caps(other).resource_group == group
                                         for other in self.operations)

    def handle(self, raw):
        request = Frame.decode(raw)
        if request.kind != Kind.REQUEST or not request.token:
            return []

        def reply(code=Reply.OK, data=b""):
            return Frame(Kind.REPLY, request.token, request.code, request.radio, bytes((code,)) + data)

        def event(code, data):
            return Frame(Kind.EVENT, request.token, code, request.radio, data)

        op, index, body = request.code, request.radio, request.body
        if op == Op.HELLO and index == DEVICE:
            info = bytes((1, self.model.minor, len(self.model.descriptors), 1, 0)) + self.model.name.encode()
            return [reply(data=info)] if body == b"\x01" else [reply(Reply.UNSUPPORTED)]
        if not 0 <= index < len(self.model.descriptors):
            return [reply(Reply.INVALID)]
        if op == Op.DESCRIPTOR and len(body) == 2:
            offset = struct.unpack("<H", body)[0]
            descriptor = self.model.descriptors[index]
            if offset >= len(descriptor):
                return [reply(Reply.INVALID)]
            return [reply(data=struct.pack("<H", len(descriptor)) + descriptor[offset:offset + 24])]
        caps = self.caps(index)
        if op not in caps.operations:
            return [reply(Reply.UNSUPPORTED)]
        if len(body) > caps.max_request:
            return [reply(Reply.INVALID)]
        if op == Op.STATUS and not body:
            state = State.SLEEPING if index in self.sleeping else State.RX if index in self.operations else State.IDLE
            unavailable = (tlv(Metadata.UNAVAILABLE_OPERATIONS, bytes(
                code for code in (Op.CONFIGURE, Op.RX, Op.TX, Op.ACQUIRE) if code in caps.operations))
                           if self.conflict(index) else b"")
            return [reply(data=bytes((state,)) + unavailable)]
        if op == Op.RSSI and not body:
            if index not in self.operations:
                return [reply(Reply.BUSY)]
            return [reply(data=metadata_bytes(rssi_half_dbm=-210))]
        if op == Op.READ_CONFIG and body in (b"\x00", b"\x01"):
            snapshot = self.configuration.get(index)
            if snapshot is None or (body[0] and index in self.sleeping):
                return [reply(data=b"\x00")]
            identifier, configured = snapshot
            return [reply(data=bytes((1, identifier)) + configured)]
        if op == Op.CANCEL:
            if body != bytes((self.operations.get(index, 0),)) or index not in self.operations:
                return [reply(Reply.INVALID)]
            token = self.operations.pop(index)
            return [Frame(Kind.EVENT, token, EventCode.COMPLETE, index, bytes((Outcome.CANCELLED,))), reply()]
        if self.conflict(index):
            return [reply(Reply.CONFLICT)]
        if op == Op.TX:
            if index not in self.configuration or not 1 <= len(body) <= caps.max_tx:
                return [reply(Reply.INVALID)]
            if caps.tx_requires_rx and index not in self.operations:
                return [reply(Reply.POLICY)]
            try:
                caps.validate_tx(caps.decode_configuration(self.configuration[index][1]), body)
            except ConfigurationError:
                return [reply(Reply.POLICY)]
            if caps.tx_quiet_ms and not self.tx_allowed:
                return [reply(Reply.WAIT)]
            self.transmitted.append((index, body))
            if caps.tx_quiet_ms:
                self.tx_allowed = False
            return [reply(), event(EventCode.COMPLETE, bytes((Outcome.SENT,)))]
        if index in self.operations:
            return [reply(Reply.BUSY)]
        if op == Op.SLEEP and not body:
            self.sleeping.add(index)
            return [reply()]
        if op in (Op.CONFIGURE, Op.ACQUIRE):
            fields = caps.families.get(body[0]) if body else None
            if fields is None:
                return [reply(Reply.INVALID)]
            size = 1 + len(fields) * 4
            options = caps.operations[Op.ACQUIRE] if op == Op.ACQUIRE else {}
            if len(body) != size + 4 * len(options):
                return [reply(Reply.INVALID)]
            try:
                caps.decode_configuration(body[:size])
                if options:
                    values = dict(zip(options, (item for item, in struct.iter_unpack("<I", body[size:]))))
                    caps.encode_arguments(Op.ACQUIRE, values)
            except (ValueError, OSError):
                return [reply(Reply.COMBINATION)]
            self.sleeping.discard(index)
            self.id = (self.id + 1) & 255
            if op == Op.CONFIGURE:
                self.configuration[index] = self.id, body[:size]
                return [reply(data=bytes((self.id,)))]
            return [reply(),
                    event(EventCode.OBSERVATION, struct.pack("<H", DETECT) + metadata_bytes(config_id=self.id)),
                    event(EventCode.PACKET, self.packet_body(index, self.id)),
                    event(EventCode.COMPLETE, bytes((Outcome.FRAME,)))]
        if op == Op.RX and not body and index in self.configuration and index not in self.sleeping:
            self.operations[index] = request.token
            return [event(EventCode.PACKET, self.packet_body(index, self.configuration[index][0])), reply()]
        if op == 128 and not body:
            return [reply(), event(EventCode.COMPLETE, bytes((Outcome.QUIET,)))]
        return [reply(Reply.INVALID)]

    def packet_body(self, index, identifier):
        fields = {"config_id": identifier}
        if Metadata.FREQUENCY_ERROR_HZ in self.caps(index).metadata:
            fields["frequency_error_hz"] = -47
        meta = metadata_bytes(**fields)
        return struct.pack("<HB", len(self.next_payload), len(meta)) + meta + self.next_payload


class VirtualTransport:
    """In-memory transport with byte encoding and disconnection support."""

    def __init__(self, device=None):
        self.device = device or VirtualDevice()
        self.pending = deque()
        self.connected = True

    def send(self, frame):
        if not self.connected:
            raise OSError("Virtual device disconnected")
        self.pending.extend(result.encode() for result in self.device.handle(frame.encode()))

    def receive(self, deadline):
        if not self.connected:
            raise OSError("Virtual device disconnected")
        return Frame.decode(self.pending.popleft()) if self.pending else None


class FixtureSerial:
    """Feed the production serial decoder with deterministic partial reads."""

    def __init__(self, peer, chunk_size=71):
        self.peer = peer
        self.chunk_size = chunk_size
        self.pending = bytearray()
        self.connected = True

    def emit(self, frames):
        for frame in frames:
            self.pending.extend(b"@" + frame.hex().encode("ascii") + b"\r\n")

    def send(self, line):
        if not self.connected:
            raise OSError("Fixture serial stream disconnected")
        self.emit(self.peer.receive(bytes.fromhex(line[1:])))

    def read_chunk(self, deadline):
        if not self.connected:
            raise OSError("Fixture serial stream disconnected")
        if not self.pending:
            return None
        chunk = bytes(self.pending[:self.chunk_size])
        del self.pending[:self.chunk_size]
        return chunk


def virtual_names():
    from .abi12_fixtures import models12
    from .conformance_fixtures import fixtures
    return (*models(), *fixtures(), *models12())


def virtual_link(model):
    from radioctl.transport import SerialFrames
    from .abi12_fixtures import Peer12, models12
    from .conformance_fixtures import Peer, fixtures
    if model in models12():
        return SerialFrames(FixtureSerial(Peer12(model)))
    if model in fixtures():
        return SerialFrames(FixtureSerial(Peer(model)))
    return VirtualTransport(VirtualDevice(model=model))


def main():
    """Serve the same device over a line stream for external clients."""
    import argparse
    import sys
    from radioctl.transport import FrameDecoder

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=virtual_names(), default="legacy")
    link = virtual_link(parser.parse_args().model)
    endpoint = link.device.handle if isinstance(link, VirtualTransport) else link.transport.peer.receive
    decoder = FrameDecoder()
    while chunk := sys.stdin.buffer.read1(4096):
        for frame in decoder.feed(chunk):
            for response in endpoint(frame.encode()):
                raw = response if isinstance(response, bytes) else response.encode()
                print("@" + raw.hex(), flush=True)


if __name__ == "__main__":
    main()
