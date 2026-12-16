"""Fixed receive-only device, with no configurable fields or metadata."""
from pathlib import Path
import sys

from core.generate import emit
from radioctl.abi import Op
from radioctl.capabilities import Field, make_descriptor

frequency = Field(1, (433920000,), default=433920000, read_only=True)
data = make_descriptor("Fixed", 1, 0, {2: (frequency,)},
                       {Op.STATUS: (), Op.RX: (), Op.CANCEL: ()}, max_request=2, minor=2)
emit(Path(sys.argv[1]), data, "Minimal", (1, 0), minor=2)
