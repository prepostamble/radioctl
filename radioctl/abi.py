"""Version 1 radioctl wire types and compile-time descriptor encoding."""

from dataclasses import dataclass
from enum import IntEnum, IntFlag
import struct


class ProtocolError(OSError):
    code = "protocol_error"


class Incompatible(ProtocolError):
    code = "abi_incompatible"


class Kind(IntEnum):
    REQUEST = 0
    REPLY = 1
    EVENT = 2


class Op(IntEnum):
    HELLO = 1
    DESCRIPTOR = 2
    CONFIGURE = 3
    RX = 4
    ACQUIRE = 5
    TX = 6
    CANCEL = 7
    STATUS = 8
    RSSI = 9
    READ_CONFIG = 10
    SLEEP = 11
    TX_POLICY = 12


class Reply(IntEnum):
    OK = 0
    INVALID = 1
    UNSUPPORTED = 2
    BUSY = 3
    DISABLED = 4
    POLICY = 5
    WAIT = 6
    FAULT = 7
    STATE = 8
    PARAMETER = 9
    RANGE = 10
    COMBINATION = 11
    CONFLICT = 12


class EventCode(IntEnum):
    PACKET = 1
    OBSERVATION = 2
    COMPLETE = 3


class Observation(IntFlag):
    FRAME = 2
    PREAMBLE = 4
    HEADER = 16
    BAD_HEADER = 32
    BAD_CRC = 64
    CAD_DONE = 128
    ACTIVITY = 256
    RADIO_TIMEOUT = 512


class Outcome(IntEnum):
    QUIET = 0
    FRAME = 1
    ACQUISITION_EXPIRED = 2
    BAD_HEADER = 3
    BAD_CRC = 4
    RADIO_TIMEOUT = 5
    FAULT = 6
    DISABLED = 7
    CANCELLED = 8
    DROPPED = 9
    SENT = 10


class State(IntEnum):
    IDLE = 0
    STARTING = 1
    RX = 2
    ACQUIRING = 3
    DISABLED = 4
    FAULT = 5
    SLEEPING = 6
    TRANSMITTING = 7
    RECOVERING = 8


class Metadata(IntEnum):
    TICK_US = 1
    RSSI_HALF_DBM = 2
    SNR_QUARTER_DB = 3
    FREQUENCY_ERROR_HZ = 4
    CONFIG_ID = 5
    CRC_OK = 6
    ENABLE_PIN = 7
    DEVICE_ERRORS = 8
    DEVICE_DETAIL = 9
    RECOVERIES = 10
    SIGNAL_RSSI_HALF_DBM = 11
    SWITCH_US = 12
    CAD_US = 13
    RX_READY_US = 14
    OCCUPIED_US = 15
    DROPPED_PACKETS = 16
    COALESCED_OBSERVATIONS = 17
    UNAVAILABLE_OPERATIONS = 18


HEADER = struct.Struct("<BBBB")
VERSION = (1, 2)
API_VERSION = (1, 2)
DEVICE = 255
MAX_RADIOS = 32
MAX_DESCRIPTOR = 4096
MAX_BODY = 4096
TLV_LIMIT = 255
PARAMS = struct.Struct("<I")
METADATA_FORMATS = {1: "<I", 2: "<h", 3: "<b", 4: "<i", 5: "<B", 6: "<B",
                    7: "<B", 8: "<H", 9: "<B", 10: "<H", 11: "<h",
                    12: "<I", 13: "<I", 14: "<I", 15: "<I", 16: "<H", 17: "<H"}


@dataclass(frozen=True)
class Frame:
    kind: int
    token: int
    code: int
    radio: int
    body: bytes = b""

    def encode(self):
        if len(self.body) > MAX_BODY:
            raise ValueError("ABI frame exceeds maximum body length")
        return HEADER.pack(self.kind, self.token, self.code, self.radio) + self.body

    @classmethod
    def decode(cls, raw):
        if not HEADER.size <= len(raw) <= HEADER.size + MAX_BODY:
            raise ProtocolError("Invalid frame length")
        return cls(*HEADER.unpack_from(raw), raw[HEADER.size:])


def tlv(tag, body):
    if len(body) > TLV_LIMIT:
        raise ValueError("TLV exceeds one-byte length")
    return bytes((tag, len(body))) + body


def tlvs(data):
    while data:
        if len(data) < 2 or len(data) < 2 + data[1]:
            raise ProtocolError("Truncated TLV")
        tag, length = data[:2]
        yield tag, data[2:2 + length]
        data = data[2 + length:]


def metadata(data):
    result = {}
    for key, raw in tlvs(data):
        if not key or key in result:
            raise ProtocolError("Reserved or duplicate metadata field")
        fmt = METADATA_FORMATS.get(key)
        if fmt is None:
            result[key] = raw
        elif len(raw) == struct.calcsize(fmt):
            result[key] = struct.unpack(fmt, raw)[0]
            if key in (Metadata.CRC_OK, Metadata.ENABLE_PIN) and result[key] not in (0, 1):
                raise ProtocolError("Invalid boolean metadata value")
        else:
            raise ProtocolError("Invalid metadata width")
    return result


def metadata_bytes(**fields):
    return b"".join(tlv(Metadata[key.upper()], struct.pack(METADATA_FORMATS[Metadata[key.upper()]], value))
                    for key, value in fields.items())
