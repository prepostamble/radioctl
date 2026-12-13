"""Discovery helpers for framed transports and Linux serial endpoints."""

from dataclasses import dataclass
from pathlib import Path

from .capabilities import Capabilities
from .session import Session
from .transport import serial_candidates, serial_frames


@dataclass(frozen=True)
class DeviceInfo:
    path: Path
    identity: str
    abi: tuple[int, int]
    firmware: tuple[int, int]
    radios: tuple[Capabilities, ...]


def probe(path, opener=serial_frames):
    """Negotiate one endpoint and return its static metadata without taking a radio into service."""
    with opener(path) as transport:
        session = Session(transport)
        radios = session.negotiate()
        return DeviceInfo(Path(path), session.identity, session.version, session.firmware_version,
                          tuple(radio.capabilities for radio in radios))


def discover(paths=None, *, opener=serial_frames, on_error=lambda path, error: None):
    for path in serial_candidates() if paths is None else paths:
        try:
            yield probe(path, opener)
        except OSError as error:
            on_error(path, error)
