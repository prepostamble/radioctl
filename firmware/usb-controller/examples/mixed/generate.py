"""Per-slot ABI 1.2 descriptors, compiled into independent engine instances."""
from pathlib import Path
import sys

from core.generate import emit
from radioctl.abi import Op, Metadata
from radioctl.capabilities import Field, make_descriptor
from radioctl.extensions12 import ChannelPlan, PacketFormat

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
RADIOS = (("chirp", 96, 96, None, 500), ("fsk", 32, 32, 9, None),
          ("monitor", 16, 0, 9, None), ("beacon", 0, 16, None, 80))

for scope, (name, rx, tx, group, deadline) in enumerate(RADIOS):
    ops = [Op.STATUS, Op.CONFIGURE, Op.READ_CONFIG]
    if rx:
        ops.append(Op.RX)
    if tx:
        ops.append(Op.TX)
    if rx or deadline:
        ops.append(Op.CANCEL)
    if scope == 0:
        family = 1
        fields = (Field(1, (868100000, 868300000)), Field(2, (125000,)), Field(3, (7, 8)))
        plans = ()
        formats = ()
    else:
        family = 2
        fields = (Field(23, (0, 1)), Field(20, (9600, 19200)), Field(25, (0, 1)))
        plans = (ChannelPlan(2, 0, "test-433", ((0, 433920000), (1, 434120000))),)
        formats = [PacketFormat(2, op, 25, code, size, size, size + 2,
                                2 if op == Op.TX else 0, 2 if op == Op.RX else 0, f"framing-{code}")
                   for op in ops if op in (Op.RX, Op.TX)
                   for code, size in enumerate((8, max(rx, tx)))]
    data = make_descriptor(name, rx, tx, {family: fields}, {op: () for op in ops},
                           (Metadata.CONFIG_ID, Metadata.RECOVERIES), minor=2,
                           confirmation=7 if rx else 1, channel_plans=plans,
                           packet_formats=formats, max_request=max(16, tx), resource_group=group)
    target = OUT / name
    target.mkdir(exist_ok=True)
    extra = [f"#define FW_ENDPOINT {name}_instance", f"#define FW_SCOPE {scope}",
             f"#define FW_COUNT {len(RADIOS)}"]
    if deadline:
        extra.append(f"#define FW_DEFERRED_TX {deadline}")
    emit(target / "radioctl_abi.h", data, "Mixed controller", (1, 0), minor=2, extra=extra)

(OUT / "registry.h").write_text(
    '#include "instance.h"\n#include "chirp/radioctl_abi.h"\n'
    + f'#define FW_FRAME_MAX {max(max(16, x[2]) for x in RADIOS)}\n'
    + ''.join(f'extern const struct instance {name}_instance;\n' for name, *_ in RADIOS)
    + 'static const struct instance *const instances[] = {'
    + ', '.join(f'&{name}_instance' for name, *_ in RADIOS) + '};\n')
