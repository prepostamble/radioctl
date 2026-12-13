"""Lossless presentation of delivered bytes and typed metadata in JSONL."""

from dataclasses import is_dataclass
from datetime import datetime, timezone
import json
from uuid import UUID
from collections.abc import Mapping

from radioctl import Metadata, Packet


def json_value(value):
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, (set, frozenset)):
        return sorted(value)
    if is_dataclass(value):
        return dict(vars(value))
    raise TypeError(type(value).__name__)


def wire_event(event, profile=None, classification=None):
    record = dict(vars(event))
    record["event"] = type(event).__name__
    record["at"] = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    if profile is not None:
        record["profile"] = profile
    if classification is not None:
        record["classification"] = classification
    if isinstance(event, Packet):
        record["payload_hex"] = record.pop("payload").hex()
    record["metadata"] = {
        (Metadata(key).name.lower() if key in Metadata._value2member_map_ else str(key)): value
        for key, value in record.get("metadata", {}).items()
    }
    return json.dumps(record, default=json_value)
