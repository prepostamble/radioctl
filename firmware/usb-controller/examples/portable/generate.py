"""Compile a finite quantized codec from one reviewed set of legal tuples."""
from pathlib import Path
import sys

from core.generate import emit
from radioctl.abi import Op, Metadata
from radioctl.capabilities import Field, make_descriptor, read_descriptor, Configuration, ConfigurationError
from radioctl.extensions12 import Constraint, PacketFormat

# A memory-only modem. Exact 25 kHz synthesizer steps, no silent rounding.
BASE = 6_489_600_000
STEP = 25_000
MODES = ((0, 16), (1, 300))
FIELDS = (Field(1, (BASE, BASE + STEP, BASE + 2 * STEP), default=BASE, width=8),
          Field(20, (4800, 9600), default=4800),
          Field(25, tuple(code for code, _ in MODES), default=0))


def build(path):
    formats = [PacketFormat(2, op, 25, code, limit, limit, limit + 2,
                            2 if op == Op.TX else 0, 2 if op == Op.RX else 0, f"mode-{code}")
               for op in (Op.RX, Op.TX) for code, limit in MODES]
    limit = max(n for _, n in MODES)
    data = make_descriptor("Test modem", limit, limit, {2: FIELDS},
                           {op: () for op in (Op.STATUS, Op.CONFIGURE, Op.READ_CONFIG, Op.RX,
                                               Op.TX, Op.CANCEL)},
                           (Metadata.CONFIG_ID, Metadata.DROPPED_PACKETS), minor=2, confirmation=7,
                           constraints=(Constraint(2, 0, 20, ((25, 1),), ((9600, 9600),)),),
                           packet_formats=formats, max_request=limit)
    caps = read_descriptor(data, minor=2)
    rows = []
    for hz in FIELDS[0].values:
        index, remainder = divmod(hz - BASE, STEP)
        if remainder or not 0 <= index <= 255:
            raise ValueError("frequency is not representable")
        for rate in FIELDS[1].values:
            for fmt in FIELDS[2].values:
                cfg = Configuration(2, {1: hz, 20: rate, 25: fmt})
                try:
                    wire = caps.encode_configuration(cfg)
                except ConfigurationError:
                    continue
                rx, tx = (caps.packet_format(cfg, op).interface_max for op in (Op.RX, Op.TX))
                rate_index, remainder = divmod(rate, 4800)
                if remainder or not 0 < rate_index <= 255 or not 0 <= fmt <= 255:
                    raise ValueError("unrepresentable hardware configuration")
                registers = f"{{{index}, {rate_index}, {fmt}}}"
                rows.append("{{" + ", ".join(map(str, wire)) + f"}}, {registers}, {rx}, {tx}}}")
    if not rows:
        raise ValueError("no encodable configurations")
    emit(path, data, "Portable", (1, 0), minor=2, extra=("#define MODE_ROWS " + ", ".join(rows),))


if __name__ == "__main__":
    build(Path(sys.argv[1]))
