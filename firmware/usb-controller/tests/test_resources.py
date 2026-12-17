"""Independent linker-layout fixtures for constrained builds."""
from pathlib import Path
import tempfile
import unittest

from resources import read_resources


class Layout(unittest.TestCase):
    def test_gaps_are_not_contiguous_storage(self):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "usb_controller.ino.hex"
            image.write_bytes(b"")
            image.with_suffix(".map").write_text(
                "C: 0010 _platform_irq_take\nC: 0020 __mcs51_genXRAMCLEAR\n"
                "X: 0000 _Ep0Buffer USBhandler\nX: 000a _Ep1Buffer USBhandler\n"
                "X: 0014 _Ep2Buffer USBhandler\n")
            for start in (0x10d, 0xf8, 0x130):
                image.with_suffix(".mem").write_text(
                    "0x00:|A|S|\nStack starts at: 0x01 with 1 bytes available\n"
                    "PAGED EXT. RAM 0x0094 0x00f8 101 256\n"
                    f"EXTERNAL RAM {start:#06x} {start + 729:#06x} 730 876\n"
                    "ROM/EPROM/FLASH 0x0000 0x0000 1 14336\n")
                if start == 0x10d:
                    xram = read_resources(image)["xram"]
                    self.assertEqual((xram["free"], xram["linker_gap"], xram["tail_free"]), (45, 20, 25))
                else:
                    with self.assertRaisesRegex(ValueError, "XRAM segments"):
                        read_resources(image)
