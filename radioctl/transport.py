"""Linux serial transport and radioctl frame adaptation."""

from array import array
from collections import deque
from contextlib import contextmanager
import fcntl
import math
import os
from pathlib import Path
import select
import termios
import time
import tty

from .abi import Frame, Incompatible, MAX_BODY, Op, ProtocolError


class ResourceBusy(BlockingIOError):
    code = "resource_busy"


@contextmanager
def open_cdc(device, on_line, on_bytes):
    fd = os.open(device, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ResourceBusy(f"{device} is already held by another radio session") from error
        original = termios.tcgetattr(fd)
        try:
            tty.setraw(fd, termios.TCSANOW)
            settings = termios.tcgetattr(fd)
            settings[2] |= termios.CLOCAL | termios.CREAD
            settings[4] = settings[5] = termios.B115200
            termios.tcsetattr(fd, termios.TCSANOW, settings)
            pins = array("i", [termios.TIOCM_DTR | termios.TIOCM_RTS])
            fcntl.ioctl(fd, termios.TIOCMBIS, pins)
            yield CdcTransport(fd, on_line, on_bytes)
        finally:
            # A transition through 1200 baud can enter the ISP.
            if termios.B1200 not in original[4:6]:
                try:
                    termios.tcsetattr(fd, termios.TCSANOW, original)
                except termios.error:
                    # A physically disconnected USB device cannot be restored.
                    pass
    except termios.error as error:
        raise OSError(str(error)) from error
    finally:
        os.close(fd)


class CdcTransport:
    def __init__(self, fd, on_line, on_bytes):
        self.fd = fd
        self.on_line = on_line
        self.on_bytes = on_bytes
        self.pending = b""

    def read_chunk(self, deadline):
        while time.monotonic() < deadline:
            remaining = None if math.isinf(deadline) else max(0, deadline - time.monotonic())
            if not select.select([self.fd], [], [], remaining)[0]:
                return None
            try:
                chunk = os.read(self.fd, 4096)
            except BlockingIOError:
                continue
            if not chunk:
                raise OSError("Serial port closed")
            self.on_bytes(chunk)
            return chunk
        return None

    def receive(self, deadline, prefixes=()):
        while (chunk := self.read_chunk(deadline)) is not None:
            *lines, self.pending = (self.pending + chunk).split(b"\n")
            if len(self.pending) > 2 * (MAX_BODY + 4) + 2:
                raise ProtocolError("Unterminated serial frame exceeds the transport limit")
            match = None
            for frame in lines:
                line = frame.rstrip(b"\r").decode("ascii", errors="backslashreplace")
                self.on_line("rx", line)
                if line.startswith(prefixes):
                    match = line
            if match is not None:
                return match
        return None

    def send(self, line):
        payload = (line + "\r\n").encode("ascii")
        pending = memoryview(payload)
        deadline = time.monotonic() + 2
        while pending:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([], [self.fd], [], remaining)[1]:
                raise TimeoutError("Serial write timed out")
            try:
                count = os.write(self.fd, pending)
            except BlockingIOError:
                continue
            if not count:
                raise OSError("Serial port closed during write")
            pending = pending[count:]
        self.on_line("tx", line)

    def command(self, line, *prefixes, timeout=1):
        self.send(line)
        return self.receive(time.monotonic() + timeout, prefixes)


class FrameDecoder:
    """Bounded incremental serial framing with restart at the next marker."""

    def __init__(self):
        self.pending = None
        self.invalid_frames = 0
        self.legacy_reply = False
        self.unframed = bytearray()

    def feed(self, chunk):
        for byte in chunk:
            if byte == ord("@"):
                if self.pending is not None:
                    self.invalid_frames += 1
                self.pending = bytearray()
                self.unframed.clear()
            elif self.pending is None:
                if byte == ord("\n"):
                    self.legacy_reply |= self.unframed == b"INVALID COMMAND"
                    self.unframed.clear()
                elif byte != ord("\r") and len(self.unframed) < 32:
                    self.unframed.append(byte)
            elif byte == ord("\n"):
                try:
                    line = self.pending.removesuffix(b"\r")
                    if len(line) % 2:
                        raise ValueError("Odd hex length")
                    yield Frame.decode(bytes.fromhex(line.decode("ascii")))
                except (ValueError, ProtocolError):
                    self.invalid_frames += 1
                finally:
                    self.pending = None
            elif byte not in b"0123456789abcdefABCDEF\r" or self.pending.endswith(b"\r") or (
                    len(self.pending) >= 2 * (MAX_BODY + 4) + (byte == ord("\r"))):
                self.pending = None
                self.invalid_frames += 1
            else:
                self.pending.append(byte)


class SerialFrames:
    def __init__(self, transport):
        self.transport = transport
        self.frames = deque()
        self.decoder = FrameDecoder()
        self.operation = None

    def send(self, frame):
        self.operation = frame.code
        self.decoder.legacy_reply = False
        self.transport.send("@" + frame.encode().hex())

    def receive(self, deadline):
        while not self.frames:
            chunk = self.transport.read_chunk(deadline)
            if chunk is None:
                return None
            self.frames.extend(self.decoder.feed(chunk))
            if not self.frames and self.operation == Op.HELLO and self.decoder.legacy_reply:
                raise Incompatible("Device responded with a text command interface. A radioctl-compatible endpoint is required")
        return self.frames.popleft()


@contextmanager
def serial_frames(path, on_raw=lambda _: None):
    with open_cdc(path, lambda *_: None, on_raw) as transport:
        yield SerialFrames(transport)


def serial_candidates():
    by_path = list(Path("/dev/serial/by-path").glob("*"))
    paths = {candidate.resolve(): candidate for candidate in sorted(by_path) if candidate.exists()}
    for pattern in ("ttyACM*", "ttyUSB*"):
        for candidate in sorted(Path("/dev").glob(pattern)):
            paths.setdefault(candidate.resolve(), candidate)
    return tuple(paths.values())
