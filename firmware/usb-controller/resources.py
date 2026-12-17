#!/usr/bin/env python3
"""Report SDCC and CH55xDuino memory use for a CH552 USB controller build."""

import argparse
import hashlib
import json
from pathlib import Path
import re


EP_BUFFERS = {"Ep0Buffer": 8, "Ep1Buffer": 8, "Ep2Buffer": 128}
SCHEMA_VERSION = 1


def memory_area(text, label):
    row = next(row.strip().split() for row in text.splitlines() if row.lstrip().startswith(label))
    return int(row[-2]), int(row[-1])


def read_resources(image):
    mem = image.with_suffix(".mem").read_text()
    symbols = image.with_suffix(".map").read_text()
    if "Undefined Global" in symbols or not re.search(
        r"^C:\s+0*[1-9a-fA-F][0-9a-fA-F]*\s+_platform_irq_take\s+", symbols, re.M
    ):
        raise ValueError("Unresolved firmware symbol or missing IRQ input")
    if image.stem == "usb_controller.ino" and not re.search(
        r"^C:\s+[0-9a-fA-F]+\s+__mcs51_genXRAMCLEAR\b", symbols, re.M
    ):
        raise ValueError("Scanner startup must clear XRAM before using zero-initialized radio state")
    flash, flash_limit = memory_area(mem, "ROM/EPROM/FLASH")
    paged, _ = memory_area(mem, "PAGED EXT. RAM")
    if paged:
        page = re.search(r"^\s*PAGED EXT\. RAM\s+(0x[0-9a-fA-F]+)\s+(0x[0-9a-fA-F]+)", mem, re.M)
        if not page or int(page[1], 16) >> 8 != int(page[2], 16) >> 8:
            raise ValueError("The CH552 paged XRAM segment crosses a 256-byte boundary")
        if int(page[1], 16) >> 8 != 0:
            raise ValueError("The CDC core expects paged XRAM in page zero")
    external, user_limit = memory_area(mem, "EXTERNAL RAM")
    stack_start, stack_free = re.search(
        r"Stack starts at: (0x\w+).* with (\d+) bytes available", mem).groups()
    stack_start, stack_free = int(stack_start, 16), int(stack_free)
    iram_map = re.findall(r"^0x[0-9a-fA-F]+:\|(.+)$", mem, re.M)
    cells = "".join(iram_map).replace("|", "")
    internal_used = sum(char not in ("S", " ") for char in cells)
    if len(cells) != stack_start + stack_free:
        raise ValueError("SDCC internal RAM map and stack region disagree")

    # These arrays are absolute symbols in the pinned CH55xDuino CDC core.
    endpoints = {}
    for symbol, size in EP_BUFFERS.items():
        address = re.search(rf"^\s*(?:X:\s+)?([0-9a-fA-F]+)\s+_{symbol}\s+USBhandler\b", symbols, re.M)
        if address is None:
            raise ValueError(f"Missing USB buffer symbol {symbol}")
        endpoints[symbol] = {"address": int(address[1], 16), "bytes": size}
    endpoints_end = max(info["address"] + info["bytes"] for info in endpoints.values())
    usb_bytes = sum(EP_BUFFERS.values())
    if endpoints_end != 148 or user_limit != 876:
        raise ValueError("Unexpected CH552 XRAM layout. Check the board/core link flags.")
    xram_total = endpoints_end + paged + external
    xram_limit = endpoints_end + user_limit
    # The linker may leave alignment holes between PSEG and XSEG. Counting
    # bytes alone does not prove that the highest allocated address fits.
    segment = re.search(r"^\s*EXTERNAL RAM\s+(0x\w+)\s+(0x\w+)", mem, re.M)
    if not segment:
        raise ValueError("Missing external RAM addresses")
    start, end = (int(item, 16) for item in segment.groups())
    if (paged and (int(page[1], 16) != endpoints_end or int(page[2], 16) + 1 != endpoints_end + paged)
            or start < endpoints_end + paged or end - start + 1 != external or end >= xram_limit):
        raise ValueError("Invalid or overlapping CH552 XRAM segments")
    if flash > flash_limit or xram_total > xram_limit:
        raise ValueError("Firmware exceeds CH552 storage limits")
    return {
        "schema": SCHEMA_VERSION,
        "image": str(image),
        "image_sha256": hashlib.sha256(image.read_bytes()).hexdigest(),
        "flash": {"used": flash, "limit": flash_limit, "free": flash_limit - flash},
        "iram": {"static_and_reserved": internal_used, "capacity": len(cells),
                 "stack_start": stack_start, "stack_available": stack_free,
                 "stack_high_water": None},
        "xram": {"paged": paged, "external": external, "usb_buffer_bytes": usb_bytes,
                 "usb_reserved": endpoints_end, "used": xram_total, "capacity": xram_limit,
                 "free": xram_limit - xram_total, "tail_free": xram_limit - end - 1,
                 "linker_gap": start - endpoints_end - paged, "usb_endpoints": endpoints},
    }


def compare(data, baseline):
    return {
        "flash_used": data["flash"]["used"] - baseline["flash"]["used"],
        "iram_static_and_reserved": data["iram"]["static_and_reserved"] - baseline["iram"]["static_and_reserved"],
        "iram_stack_available": data["iram"]["stack_available"] - baseline["iram"]["stack_available"],
        "xram_used": data["xram"]["used"] - baseline["xram"]["used"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="Intel HEX image beside its .mem and .map")
    parser.add_argument("--baseline", type=Path, help="prior resource JSON")
    parser.add_argument("--fail-on-growth", action="store_true")
    args = parser.parse_args()
    if args.fail_on_growth and not args.baseline:
        parser.error("--fail-on-growth requires --baseline")
    data = read_resources(args.image)
    if args.baseline is not None:
        data["delta"] = compare(data, json.loads(args.baseline.read_text()))
    print(json.dumps(data, indent=2))
    if args.fail_on_growth:
        delta = data["delta"]
        if (delta["flash_used"] > 0 or delta["iram_static_and_reserved"] > 0
                or delta["iram_stack_available"] < 0 or delta["xram_used"] > 0):
            parser.exit(1, "Controller firmware resources regressed against the supplied baseline\n")


if __name__ == "__main__":
    main()
