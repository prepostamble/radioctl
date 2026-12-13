#!/usr/bin/env python3
"""Generate the controller ABI definitions and ROM descriptor."""

import argparse
from pathlib import Path

from descriptor import (CONTROLLER_IDENTITY, CONTROLLER_433_IDENTITY, CONTROLLER_433_IMAGE,
                                    CONTROLLER_433_RX, PHY, UK_TX_POLICY, UK_TX_PHY, descriptor)
from radioctl.abi import EventCode, Kind, Metadata, Op, Outcome, Reply

CONTROLLER_WIRE_VERSION = (1, 1)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=("legacy-868", "rx-433", "uk-869"), default="uk-869")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    definitions = ["/* Generated from radioctl/abi.py and firmware/usb-controller/descriptor.py. */",
                   "#ifndef CONTROLLER_RADIOCTL_ABI_H", "#define CONTROLLER_RADIOCTL_ABI_H",
                   f"#define CTL_ABI_MAJOR {CONTROLLER_WIRE_VERSION[0]}", f"#define CTL_ABI_MINOR {CONTROLLER_WIRE_VERSION[1]}"]
    identity, frequency = CONTROLLER_IDENTITY, PHY[0].values
    if args.variant == "rx-433":
        identity, frequency = CONTROLLER_433_IDENTITY, CONTROLLER_433_RX
        definitions.extend(["#ifdef CONTROLLER_TX", '#error "The 433 MHz target is receive-only"', "#endif",
                            f"#define CTL_FIXED_IMAGE_FREQ1 0x{CONTROLLER_433_IMAGE[0]:02x}",
                            f"#define CTL_FIXED_IMAGE_FREQ2 0x{CONTROLLER_433_IMAGE[1]:02x}"])
    elif args.variant == "uk-869":
        hz = UK_TX_PHY.fields[1]
        # Antenna-port measurements must establish these allowances before arming.
        occupied_half, max_offset = 100000, 20000
        if not UK_TX_POLICY.low_hz <= hz-occupied_half-max_offset < hz+occupied_half+max_offset <= UK_TX_POLICY.high_hz:
            raise ValueError("TX profile exceeds the conservative sub-band envelope")
        definitions.extend([f"#define CTL_TX_HZ {hz}UL",
                            f"#define CTL_TX_BOOT_MS {UK_TX_POLICY.quarantine_ms}UL",
                            f"#define CTL_TX_LIMIT_UNITS {UK_TX_POLICY.limit_ms//UK_TX_POLICY.unit_ms}U",
                            f"#define CTL_TX_RESERVE_UNITS {UK_TX_POLICY.reserve_units}U",
                            "#define CTL_UPGRADE_BYTES 3"])
    definitions.extend([f'#define CTL_IDENTITY "{identity}"',
                        f"#define CTL_RX_MIN_HZ {frequency[0]}UL",
                        f"#define CTL_RX_MAX_HZ {frequency[1]}UL"])
    for prefix, enum in (("", Kind), ("", Op), ("REPLY_", Reply), ("EVENT_", EventCode), ("META_", Metadata)):
        definitions.extend(f"#define CTL_{prefix}{item.name} {item.value}" for item in enum)
    for item in Outcome:
        name = {"FAULT": "FAILED", "RADIO_TIMEOUT": "TIMEOUT"}.get(item.name, item.name)
        definitions.append(f"#define CTL_{name} {item.value}")
    definitions.extend(f"#define CTL_{name} {value}" for value, name in enumerate(
        ("IDLE", "STARTING", "RECEIVING", "ACQUIRING", "DISABLED_STATE", "FAULT_STATE")))
    definitions.append("#define CTL_PENDING 255")
    data = descriptor(args.variant)
    definitions.extend(["#ifdef RADIOCTL_DESCRIPTOR", "static const __code uint8_t descriptor[] = {"])
    definitions.extend("    " + ", ".join(f"0x{byte:02x}" for byte in data[i:i + 12]) + ","
                       for i in range(0, len(data), 12))
    definitions.extend(["};", "#endif", "#endif"])
    args.output.write_text("\n".join(definitions) + "\n")


if __name__ == "__main__":
    main()
