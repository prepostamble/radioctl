#!/usr/bin/env python3
"""Generate the controller ABI definitions and ROM descriptor."""

import argparse
from pathlib import Path

from descriptor import (CONTROLLER_IDENTITY, CONTROLLER_433_IDENTITY, CONTROLLER_433_IMAGE,
                        UK_TX_POLICY, UK_TX_PHY, descriptor)
from core.generate import emit
from radioctl.abi import Op, Observation
from radioctl.capabilities import read_descriptor


def sx_constraints(data):
    """The small register encoder specializes the schema. Reject unimplemented shapes."""
    caps = read_descriptor(data, minor=1)
    phy = caps.families[1]
    acquire = caps.operations[Op.ACQUIRE]
    operations = {Op.RX, Op.STATUS, Op.CONFIGURE, Op.READ_CONFIG, Op.ACQUIRE, Op.RSSI, Op.CANCEL}
    if caps.max_tx:
        operations.add(Op.TX)
    if caps.tx_airtime:
        operations.add(Op.TX_POLICY)
    if (set(caps.operations) != operations or set(caps.families) != {1} or
            list(phy) != list(range(1, 7)) or list(acquire) != [1, 2, 3, 4] or
            any(fields for op, fields in caps.operations.items() if op != Op.ACQUIRE) or
            any(f.width != 4 or f.kind or f.unit is not None or f.requires or f.step or f.bounds or f.read_only
                for f in (*phy.values(), *acquire.values())) or
            [k for k, f in phy.items() if not f.ranged] != [2] or
            [k for k, f in acquire.items() if not f.ranged] != [2] or
            phy[2].values != (62500, 125000, 250000, 500000) or
            phy[3].values != (7, 12) or phy[4].values != (5, 8) or
            phy[5].values != (0, 255) or phy[6].values != (1, 65535) or
            acquire[1].values != (1, 60000) or acquire[2].values != (1, 2, 4, 8, 16) or
            any(acquire[i].values != (0, 255) for i in (3, 4)) or
            caps.observations != sum(Observation) or caps.metadata != set(range(1, 18)) - {4} or
            caps.readback != 7 or caps.max_rx != 255 or caps.max_request < 41 or
            caps.max_tx not in (0, 32, 255) or bool(caps.tx_airtime) != (caps.max_tx == 255)):
        raise ValueError("Unsupported SX126x encoding or feature")
    if phy[1].values != ((430000000, 440000000) if not caps.max_tx else (850000000, 930000000)):
        raise ValueError("Unsupported tuning or calibration range")
    yield "#define CTL_BW_HALF_KHZ " + ", ".join(str(v // 500) for v in phy[2].values)
    yield f"#define CTL_TX_CONFIG_METADATA {int(bool(caps.tx_airtime))}"
    if caps.max_tx:
        tx = caps.tx_fixed
        if (not tx or not caps.tx_requires_rx or caps.tx_max_dbm != 0 or
                not phy[1].accepts(tx.fields[1]) or
                tuple(tx.fields[i] for i in range(2, 7)) != (125000, 7, 5, 18, 8) or
                (caps.tx_airtime and caps.tx_airtime != UK_TX_POLICY) or
                (not caps.tx_airtime and caps.tx_quiet_ms != 40000)):
            raise ValueError("TX profile outside the validated register and accounting model")
        hz = tx.fields[1]
        if hz != (869525000 if caps.tx_airtime else 868100000):
            raise ValueError("Frequency outside the validated TX policy")
        yield f"#define CTL_TX_HZ {hz}UL"
        yield f"#define CTL_TX_QUIET_MS {caps.tx_quiet_ms}UL"
        steps = ((hz << 14) + 7812) // 15625
        yield "#define CTL_TX_PLL " + ", ".join(hex(b) for b in steps.to_bytes(4, "big"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=("legacy-868", "rx-433", "uk-869"), default="uk-869")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    data = descriptor(args.variant)
    definitions = list(sx_constraints(data))
    definitions.extend(["#if (CTL_MAX_TX != 0) != defined(CONTROLLER_TX)",
                        '#error "TX selection and descriptor disagree"', "#endif"])
    identity = CONTROLLER_IDENTITY
    if args.variant == "rx-433":
        identity = CONTROLLER_433_IDENTITY
        definitions.extend(["#ifdef CONTROLLER_TX", '#error "The 433 MHz target is receive-only"', "#endif",
                            f"#define CTL_FIXED_IMAGE_FREQ1 0x{CONTROLLER_433_IMAGE[0]:02x}",
                            f"#define CTL_FIXED_IMAGE_FREQ2 0x{CONTROLLER_433_IMAGE[1]:02x}"])
    elif args.variant == "uk-869":
        hz = UK_TX_PHY.fields[1]
        # Antenna-port measurements must establish these allowances before arming.
        occupied_half, max_offset = 100000, 20000
        if not UK_TX_POLICY.low_hz <= hz-occupied_half-max_offset < hz+occupied_half+max_offset <= UK_TX_POLICY.high_hz:
            raise ValueError("TX profile exceeds the conservative sub-band envelope")
        definitions.extend([f"#define CTL_TX_BOOT_MS {UK_TX_POLICY.quarantine_ms}UL",
                            f"#define CTL_TX_LIMIT_UNITS {UK_TX_POLICY.limit_ms//UK_TX_POLICY.unit_ms}U",
                            f"#define CTL_TX_RESERVE_UNITS {UK_TX_POLICY.reserve_units}U"])
    modern = descriptor(args.variant, modern=True) if args.variant == "uk-869" else None
    version = (2, 6) if modern else (2, 4)
    emit(args.output, data, identity, version, extra=definitions, upgrade=modern)


if __name__ == "__main__":
    main()
