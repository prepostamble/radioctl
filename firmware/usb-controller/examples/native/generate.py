"""Three build-time personalities for the same memory-only radio."""
import sys
from pathlib import Path

from core.generate import emit
from radioctl.abi import Metadata, Op
from radioctl.capabilities import Field, make_descriptor


def build(mode):
    if mode == "tx":
        # An immutable channel. No configuration, measurement or RX API.
        return make_descriptor("Sink", 0, 300,
                               {2: (Field(1, (915000000,), default=915000000, read_only=True),)},
                               {Op.STATUS: (), Op.TX: ()}, max_request=301, minor=2)
    operations = {Op.CONFIGURE: (), Op.READ_CONFIG: (), Op.STATUS: (), Op.CANCEL: ()}
    if mode == "wide":
        operations[Op.RX] = ()
        fields = (Field(1, (6489600000, 7987200000), default=6489600000, width=8),)
        return make_descriptor("Wide sampler", 300, 0, {32: fields}, operations,
                               (Metadata.CONFIG_ID,), max_request=32, minor=2, confirmation=7)
    if mode == "sample":
        # A single sample with one argument. There is no continuous receive.
        operations[Op.ACQUIRE] = (Field(1, (1, 1000), True),)
        return make_descriptor("FSK sample", 12, 0, {2: (Field(20, (4800, 9600)),)},
                               operations, max_request=32, minor=2)
    raise ValueError(mode)


if __name__ == "__main__":
    emit(Path(sys.argv[2]), build(sys.argv[1]), "Native " + sys.argv[1], (1, 0), minor=2)
