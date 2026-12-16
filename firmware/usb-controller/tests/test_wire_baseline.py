"""Replay unmodified 866376f simulator exchanges without the Python ABI encoder."""
import os
from pathlib import Path
import subprocess
import unittest


@unittest.skipUnless(os.environ.get("FRAMEWORK_BUILD"), "make test")
class Replay(unittest.TestCase):
    def test_original_frames(self):
        for variant in ("uk-869", "legacy-868", "rx-433"):
            with self.subTest(variant=variant):
                path = Path(__file__).resolve().parents[1] / "validation" / (variant + ".txt")
                requests, expected = [], []
                modern = False
                for line in path.read_text().splitlines():
                    if line.startswith("> "):
                        requests.append(line[2:])
                        modern |= line.endswith("01ff0102")
                        continue
                    if modern and line.startswith("@01") and line[5:9] == "0200":
                        # Tag 21 adds three bytes to the negotiated view only.
                        original = bytes.fromhex(line[1:])
                        offset = int.from_bytes(bytes.fromhex(requests[-1][1:])[4:], "little")
                        total = int.from_bytes(original[5:7], "little")
                        extra = bytes([21, 1, 7]) if offset + len(original[7:]) == total else b""
                        line = "@" + (original[:5] + (total + 3).to_bytes(2, "little") + original[7:] + extra).hex()
                    expected.append(line)
                executable = Path(os.environ["FRAMEWORK_BUILD"]) / variant / "controller-sim"
                actual = subprocess.run([executable], input="\n".join(requests) + "\n", text=True,
                                        stdout=subprocess.PIPE, check=True, timeout=10)
                self.assertEqual(actual.stdout.splitlines(), expected)
