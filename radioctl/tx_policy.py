"""Optional TX airtime policy capability and status records."""

from dataclasses import dataclass
import re
import struct

from .abi import ProtocolError

DESCRIPTOR = 22
DETAIL_RETRY_MS = 4
ARM_REQUEST = b"\x01LR"
FORMAT = struct.Struct("<IIHIIBH")
STATUS = struct.Struct("<BHIB")
ARMED, QUARANTINE, TIMING_FAULT = (1, 2, 4)


@dataclass(frozen=True)
class AirtimePolicy:
    name: str
    low_hz: int
    high_hz: int
    duty_permille: int
    window_ms: int
    quarantine_ms: int
    unit_ms: int
    reserve_units: int

    @property
    def limit_ms(self):
        return self.window_ms * self.duty_permille // 1000

    @property
    def reserve_ms(self):
        return self.reserve_units * self.unit_ms

    def encode(self):
        values = (self.low_hz, self.high_hz, self.duty_permille, self.window_ms,
                  self.quarantine_ms, self.unit_ms, self.reserve_units)
        return FORMAT.pack(*values) + self.name.encode("ascii")

    @classmethod
    def decode(cls, raw):
        if len(raw) <= FORMAT.size:
            raise ProtocolError("Truncated TX airtime policy")
        try:
            name = raw[FORMAT.size:].decode("ascii")
        except UnicodeError as error:
            raise ProtocolError("Invalid TX policy name") from error
        policy = cls(name, *FORMAT.unpack_from(raw))
        if (not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", name)
                or not 0 < policy.low_hz < policy.high_hz
                or not 0 < policy.duty_permille <= 1000
                or not policy.window_ms <= policy.quarantine_ms < (1 << 31)
                or not policy.unit_ms or not policy.reserve_units
                or not policy.reserve_ms <= policy.limit_ms <= 65535 * policy.unit_ms):
            raise ProtocolError("Invalid TX airtime policy bounds")
        return policy


@dataclass(frozen=True)
class AirtimeStatus:
    armed: bool
    quarantine: bool
    fault: bool
    used_ms: int
    remaining_ms: int
    retry_ms: int
    estimated_ms: int
    reservation_ms: int

    @classmethod
    def decode(cls, raw, policy):
        if len(raw) != STATUS.size:
            raise ProtocolError("Invalid TX airtime status size")
        flags, used_units, retry, estimate = STATUS.unpack(raw)
        used = used_units * policy.unit_ms
        estimate_ms = estimate * policy.unit_ms
        if (flags & ~7 or used > policy.limit_ms or retry > policy.quarantine_ms
                or bool(flags & QUARANTINE) and (not retry or used)
                or bool(estimate) and estimate_ms > policy.reserve_ms):
            raise ProtocolError("Invalid TX airtime status")
        return cls(bool(flags & ARMED), bool(flags & QUARANTINE), bool(flags & TIMING_FAULT), used,
                   0 if flags & (QUARANTINE | TIMING_FAULT) else policy.limit_ms - used,
                   retry, estimate_ms, policy.reserve_ms)
