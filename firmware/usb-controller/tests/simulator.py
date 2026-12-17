"""Framed transport for the controller's C simulator."""

from collections import deque
import subprocess

from radioctl.abi import Frame

ACQUIRE = {1: 250, 2: 2, 3: 22, 4: 10}


class FirmwareTransport:
    def __init__(self, executable, *args):
        self.process = subprocess.Popen([executable, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.pending = deque()

    def close(self):
        self.process.stdin.close()
        self.process.wait(timeout=3)
        self.process.stdout.close()
        if self.process.returncode:
            raise AssertionError(f"Firmware simulator exited {self.process.returncode}")

    def exchange(self, line):
        self.process.stdin.write(line + "\n")
        self.process.stdin.flush()
        while True:
            item = self.process.stdout.readline()
            if not item:
                raise OSError("Firmware simulator disconnected")
            if item.startswith("@"):
                self.pending.append(Frame.decode(bytes.fromhex(item[1:].strip())))
            elif item.startswith(":"):
                return item.strip()

    def send(self, frame):
        self.exchange("@" + frame.encode().hex())

    def receive(self, deadline):
        return self.pending.popleft() if self.pending else None
