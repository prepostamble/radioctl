"""Versioned JSON messages for a local radioctl daemon."""

import json
import os
from pathlib import Path

from .abi import Observation
from .capabilities import Configuration
from .session import Completion, ExtensionEvent, ObservationEvent, Packet

VERSION = 1
MAX_LINE = 300_000  # Enough for all 32 maximum-size descriptors in hex.


class DaemonError(OSError):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code = code
        self.details = details


def socket_path(path=None):
    if path is not None:
        return Path(path).absolute()
    if hint := os.environ.get("RADIOCTL_SOCKET"):
        return Path(hint).absolute()
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    return (Path(runtime) if runtime else Path.home() / ".cache") / "radioctl" / "control.sock"


def encode(message):
    data = json.dumps(message, separators=(",", ":")).encode() + b"\n"
    if len(data) > MAX_LINE:
        raise DaemonError("ipc_message_size", "Daemon message is too large")
    return data


def decode(line):
    if not line.endswith(b"\n") or len(line) > MAX_LINE:
        raise DaemonError("invalid_ipc", "Invalid or oversized daemon message")
    try:
        message = json.loads(line)
    except (ValueError, RecursionError) as error:
        raise DaemonError("invalid_ipc", "Malformed daemon JSON") from error
    if not isinstance(message, dict):
        raise DaemonError("invalid_ipc", "A daemon message must be an object")
    return message


def encode_metadata(record):
    return {str(key): {"hex": value.hex()} if isinstance(value, bytes) else value for key, value in record.items()}


def decode_metadata(record):
    return {int(key): bytes.fromhex(value["hex"]) if isinstance(value, dict) else
            tuple(value) if isinstance(value, list) else value for key, value in record.items()}


def pack_event(event, token):
    record = {"radio": event.radio, "token": token}
    if isinstance(event, ExtensionEvent):
        return {**record, "kind": "extension", "code": event.code, "payload": event.payload.hex()}
    record["metadata"] = encode_metadata(event.metadata)
    config = event.configuration
    if config is not None:
        record["configuration"] = {"family": config.family, "fields": dict(config.fields)}
    if isinstance(event, Packet):
        return {**record, "kind": "packet", "payload": event.payload.hex()}
    if isinstance(event, ObservationEvent):
        return {**record, "kind": "observation", "flags": int(event.flags)}
    return {**record, "kind": "completion", "outcome": event.outcome}


def unpack_event(record):
    key = record["radio"], record["token"]
    kind = record["kind"]
    if kind == "extension":
        return ExtensionEvent(*key, record["code"], bytes.fromhex(record["payload"]))
    fields = decode_metadata(record["metadata"])
    settings = record.get("configuration")
    config = None if settings is None else Configuration(settings["family"], {
        int(key): value for key, value in settings["fields"].items()})
    if kind == "packet":
        return Packet(*key, bytes.fromhex(record["payload"]), fields, config)
    if kind == "observation":
        return ObservationEvent(*key, Observation(record["flags"]), fields, config)
    if kind == "completion":
        return Completion(*key, record["outcome"], fields, config)
    raise DaemonError("invalid_ipc", "Unknown daemon event")
