"""Experimental Reticulum interface for a radio managed by radioctld."""

from collections import OrderedDict, deque
from dataclasses import dataclass, field
from pathlib import Path
from queue import Empty, Full, Queue
import re
import secrets
import struct
from threading import Event, Thread
import time
import zlib

import RNS
from RNS.Interfaces.Interface import Interface

from radioctl.abi import Metadata, Op, Outcome, Reply, State
from radioctl.configuration import resolve_fields
from radioctl.daemon_client import Connection, DaemonSession
from radioctl.profiles import Profile, validate_profile
from radioctl.session import Completion, Packet, Rejected


HEADER = struct.Struct("!2sH6sBB")
MAGIC = b"R\x01"
CHECKSUM = struct.Struct("!I")
MTU = 564
MIN_FRAME = HEADER.size + (MTU + CHECKSUM.size + 254) // 255


@dataclass
class Assembly:
    expires: float
    count: int
    parts: dict = field(default_factory=dict)


class Framing:
    def __init__(self, network, frame_bytes, lifetime):
        if not MIN_FRAME <= frame_bytes <= 255:
            raise ValueError(f"frame_bytes must be between {MIN_FRAME} and 255")
        self.network = network
        self.frame_bytes = frame_bytes
        self.chunk_bytes = frame_bytes - HEADER.size
        self.lifetime = lifetime
        self.pending = OrderedDict()
        self.finished = OrderedDict()

    def encode(self, data):
        if not 0 < len(data) <= MTU:
            raise ValueError("Reticulum datagram is outside the adapter MTU")
        body = data + CHECKSUM.pack(zlib.crc32(data))
        tag = secrets.token_bytes(6)
        count = (len(body) + self.chunk_bytes - 1) // self.chunk_bytes
        return deque(
            HEADER.pack(MAGIC, self.network, tag, index, count)
            + body[index * self.chunk_bytes:(index + 1) * self.chunk_bytes]
            for index in range(count)
        )

    def receive(self, frame, now):
        if not HEADER.size < len(frame) <= self.frame_bytes:
            return None
        magic, network, tag, index, count = HEADER.unpack_from(frame)
        if magic != MAGIC or network != self.network or index >= count:
            return None
        body = frame[HEADER.size:]
        last = index == count - 1
        if (not last and len(body) != self.chunk_bytes
                or (count - 1) * self.chunk_bytes + 1 > MTU + CHECKSUM.size
                or index * self.chunk_bytes + len(body) > MTU + CHECKSUM.size):
            return None

        while self.pending and next(iter(self.pending.values())).expires <= now:
            self.pending.popitem(last=False)
        while self.finished and next(iter(self.finished.values())) <= now:
            self.finished.popitem(last=False)
        if tag in self.finished:
            return None
        assembly = self.pending.get(tag)
        if assembly is None:
            if len(self.pending) == 32:
                self.pending.popitem(last=False)
            assembly = self.pending[tag] = Assembly(now + self.lifetime, count)
        if assembly.count != count or assembly.parts.get(index, body) != body:
            del self.pending[tag]
            return None
        assembly.parts[index] = body
        if len(assembly.parts) != count:
            return None

        data = b"".join(assembly.parts[i] for i in range(count))
        del self.pending[tag]
        if len(data) <= CHECKSUM.size:
            return None
        payload, trailer = data[:-CHECKSUM.size], data[-CHECKSUM.size:]
        if CHECKSUM.pack(zlib.crc32(payload)) != trailer:
            return None
        if len(self.finished) == 128:
            self.finished.popitem(last=False)
        self.finished[tag] = now + self.lifetime
        return payload


class RadioLink:
    """Drive one daemon session from a single thread while Reticulum queues TX."""

    def __init__(self, interface, config):
        self.interface = interface
        self.device = str(Path(config["device"]).expanduser())
        self.profile = Path(config["profile"]).expanduser()
        socket = config.get("socket")
        self.socket = None if socket is None else Path(socket).expanduser()
        self.index = config.as_int("radio") if "radio" in config else 0
        network = config["network"]
        if not re.fullmatch(r"[0-9a-fA-F]{4}", network):
            raise ValueError("network must be four hexadecimal digits")
        frame_bytes = config.as_int("frame_bytes") if "frame_bytes" in config else 32
        self.lifetime = config.as_int("packet_lifetime") if "packet_lifetime" in config else 120
        self.tx_timeout = config.as_int("tx_timeout") if "tx_timeout" in config else 10
        if not 1 <= self.lifetime <= 7200 or not 1 <= self.tx_timeout <= 180:
            raise ValueError("packet_lifetime must be 1–7200s and tx_timeout must be 1–180s")
        self.tx_enabled = ("allow_tx" in config and config.as_bool("allow_tx")
                           and ("outgoing" not in config or config.as_bool("outgoing")))
        self.framing = Framing(int(network, 16), frame_bytes, self.lifetime)
        self.queue = Queue(maxsize=8)
        self.stop = Event()
        self.rx_token = None
        self.next_tx = 0

    def log(self, message, level):
        RNS.log(f"{self.interface}: {message}", level)

    def enqueue(self, data):
        if not self.tx_enabled or not self.interface.online or self.stop.is_set():
            return
        if not 0 < len(data) <= MTU:
            self.log("Discarded outbound datagram outside the adapter MTU", RNS.LOG_WARNING)
            return
        try:
            self.queue.put_nowait((time.monotonic() + self.lifetime, bytes(data)))
        except Full:
            self.log("TX queue full, dropped outbound datagram", RNS.LOG_WARNING)

    def run(self):
        try:
            with Connection(self.socket) as connection:
                self.session = DaemonSession(connection, self.device)
                radios = self.session.negotiate()
                if not 0 <= self.index < len(radios):
                    raise ValueError("radio index is outside the advertised set")
                self.radio = radios[self.index]
                caps = self.radio.capabilities
                validated = validate_profile(Profile.load(self.profile), self.radio)
                self.configuration = validated.configuration
                caps.encode_configuration(self.configuration, Op.RX)
                caps.require_operation(Op.CANCEL)
                caps.require_operation(Op.STATUS)
                if self.framing.frame_bytes > caps.max_rx:
                    raise ValueError("frame_bytes exceeds the radio RX limit")
                if self.tx_enabled:
                    if self.framing.frame_bytes > caps.max_request:
                        raise ValueError("frame_bytes exceeds the radio request limit")
                    caps.validate_tx_size(self.configuration, self.framing.frame_bytes)
                self.rx_arguments = validated.operations.get(Op.RX)
                if self.rx_arguments is None:
                    self.rx_arguments = resolve_fields(caps.operations[Op.RX], {}, 1, Op.RX)
                self.session.claim(self.index)
                self.check_running()
                self.configuration_id = self.radio.prepare_configuration(self.configuration)
                self.start_rx(verify=True)
                self.check_running()
                self.interface.online = True
                self.log("Ready" if self.tx_enabled else "Ready (receive-only)", RNS.LOG_NOTICE)
                self.loop()
        except (OSError, ValueError) as error:
            if not self.stop.is_set():
                self.log(f"Offline: {error}. Restart Reticulum to reopen the interface.", RNS.LOG_ERROR)
        finally:
            self.interface.online = False

    def check_running(self):
        if self.stop.is_set():
            raise InterruptedError("Interface detached")

    def start_rx(self, verify=False):
        self.check_running()
        self.rx_token = self.radio.operate(Op.RX, self.rx_arguments)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            self.check_running()
            status = self.radio.status()
            if status.state == State.RX:
                if verify and self.radio.capabilities.supports_readback(effective=True):
                    actual = self.radio.read_configuration(effective=True)
                    if (actual is None or actual.configuration != self.configuration
                            or (self.configuration_id is not None and actual.identifier != self.configuration_id)):
                        raise OSError("Radio did not confirm the requested RX configuration")
                return
            if status.state in (State.DISABLED, State.FAULT):
                raise OSError(f"Radio RX state is {status.state.name}")
            self.dispatch(self.session.next_event(.05))
        raise TimeoutError("Radio did not enter continuous RX")

    def stop_rx(self):
        token = self.rx_token
        self.radio.cancel(token)
        completion = self.wait_completion(token, 5)
        self.rx_token = None
        if completion.outcome != Outcome.CANCELLED:
            raise OSError(f"Unexpected RX completion {completion.outcome}")

    def dispatch(self, event):
        if event is None or event.radio != self.index or event.token != self.rx_token:
            return
        if isinstance(event, Completion):
            raise OSError(f"Continuous RX ended ({event.outcome})")
        if isinstance(event, Packet) and event.metadata.get(Metadata.CRC_OK, 1):
            data = self.framing.receive(event.payload, time.monotonic())
            if data is not None:
                self.interface.process_incoming(data)

    def wait_completion(self, token, seconds):
        deadline = time.monotonic() + seconds
        while (remaining := deadline - time.monotonic()) > 0:
            self.check_running()
            event = self.session.next_event(min(remaining, .1))
            if isinstance(event, Completion) and (event.radio, event.token) == (self.index, token):
                return event
            self.dispatch(event)
        raise TimeoutError("Radio operation did not confirm completion")

    def send_fragment(self, frame, expires):
        """Return True for a sent fragment, False for a failed one, or None to defer."""
        caps = self.radio.capabilities
        if caps.tx_airtime is not None:
            policy = self.radio.tx_policy(len(frame))
            if not policy.armed or policy.fault:
                self.log("Firmware TX gate closed or faulted, discarded outbound datagram", RNS.LOG_WARNING)
                return False
            if policy.retry_ms:
                self.next_tx = time.monotonic() + policy.retry_ms / 1000
                self.log(f"Firmware deferred TX for {policy.retry_ms / 1000:g}s", RNS.LOG_NOTICE)
                return None

        pause_rx = not caps.tx_requires_rx
        if pause_rx:
            self.stop_rx()
        self.check_running()
        if time.monotonic() >= expires:
            if pause_rx:
                self.start_rx()
            self.log("Outbound datagram expired before TX", RNS.LOG_WARNING)
            return False
        try:
            token = self.radio.transmit(frame)
        except Rejected as error:
            if error.status == Reply.WAIT:
                delay = error.details.get("retry_ms", caps.tx_quiet_ms or 1000)
                self.next_tx = time.monotonic() + delay / 1000
                result = None
            else:
                self.log(f"TX rejected, discarded outbound datagram ({error})", RNS.LOG_WARNING)
                result = False
        else:
            sent = self.wait_completion(token, self.tx_timeout)
            self.next_tx = time.monotonic() + (caps.tx_quiet_ms or 0) / 1000
            result = sent.outcome == Outcome.SENT
            if not result:
                self.log(f"TX failed, discarded outbound datagram ({sent.outcome})", RNS.LOG_WARNING)
        if pause_rx:
            self.start_rx()
        return result

    def loop(self):
        frames = None
        while not self.stop.is_set():
            self.dispatch(self.session.next_event(.05))
            if frames is None:
                try:
                    expires, data = self.queue.get_nowait()
                except Empty:
                    continue
                frames = self.framing.encode(data)
            now = time.monotonic()
            if now >= expires:
                self.log("Outbound datagram expired before all fragments were sent", RNS.LOG_WARNING)
                frames = None
            elif now >= self.next_tx:
                result = self.send_fragment(frames[0], expires)
                if result is False:
                    frames = None
                elif result is True:
                    frames.popleft()
                    if not frames:
                        self.interface.txb += len(data)
                        frames = None


class RadioctlInterface(Interface):
    DEFAULT_IFAC_SIZE = 8
    FIXED_MTU = True
    IN = True

    def __init__(self, owner, configuration):
        super().__init__()
        self.owner = owner
        config = Interface.get_config_obj(configuration)
        self.name = config["name"]
        self.HW_MTU = MTU
        self.bitrate = 1000
        self.link = RadioLink(self, config)
        self.worker = Thread(target=self.link.run, name=f"radioctl-{self.name}", daemon=True)

    def final_init(self):
        self.worker.start()

    def process_outgoing(self, data):
        self.link.enqueue(data)

    def process_incoming(self, data):
        self.rxb += len(data)
        try:
            self.owner.inbound(data, self)
        except Exception as error:
            self.link.log(f"Reticulum rejected incoming datagram ({error})", RNS.LOG_WARNING)

    def detach(self):
        self.link.stop.set()
        self.online = False
        self.detached = True

    def __str__(self):
        return f"RadioctlInterface[{self.name}]"


interface_class = RadioctlInterface
