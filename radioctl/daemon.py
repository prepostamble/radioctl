"""Own physical radio sessions and multiplex them over a private Unix socket."""

import argparse
from collections import Counter
from dataclasses import dataclass, field
import fcntl
import logging
import os
from pathlib import Path
from queue import Empty, Full, Queue
import signal
import socket
import socketserver
import stat
import struct
from threading import BoundedSemaphore, Event, Lock, Thread, current_thread, main_thread
import time

from .abi import Observation, Op, Outcome, ProtocolError, Reply
from .capabilities import ConfigurationError
from .ipc import DaemonError, MAX_LINE, VERSION, decode, encode, encode_metadata, pack_event, socket_path
from .session import Completion, ObservationEvent, Operation, Packet, Rejected, Session
from .transport import serial_candidates, serial_frames
from .tx_policy import ARM_REQUEST


LOG = logging.getLogger(__name__)
DEVICE_METHODS = {"attach", "claim", "request", "cancel", "subscribe", "stats"}
READ_OPERATIONS = {Op.STATUS, Op.READ_CONFIG, Op.RSSI}
WRITE_OPERATIONS = {Op.CONFIGURE, Op.RX, Op.ACQUIRE, Op.TX, Op.SLEEP}
START_OPERATIONS = {Op.RX, Op.ACQUIRE, Op.TX}


def error_record(error):
    record = {"code": getattr(error, "code", "invalid_request"), "message": str(error),
              "details": getattr(error, "details", {})}
    if isinstance(error, ConfigurationError):
        record["configuration"] = True
    if isinstance(error, Rejected):
        details = error.details
        record["reply"] = {"status": int(error.status), "op": int(error.op), "radio": error.radio,
                           "body": details.get("raw_detail", "")}
    return record


class Peer:
    def __init__(self, sock):
        self.socket = sock
        self.output = Queue(128)
        self.closed = Event()
        self.device = None
        self.readonly = True
        self.subscriptions = set()
        self.writer = Thread(target=self.write, daemon=True)
        self.writer.start()

    def queue(self, message, after=None):
        if not self.closed.is_set():
            try:
                self.output.put_nowait((encode(message), after))
            except (Full, DaemonError):
                self.close()

    def respond(self, identifier, result, after=None):
        self.queue({"id": identifier, "result": result}, after)

    def reject(self, identifier, error):
        self.queue({"id": identifier, "error": error_record(error)})

    def write(self):
        try:
            while not self.closed.is_set():
                try:
                    line, after = self.output.get(timeout=.2)
                except Empty:
                    continue
                self.socket.sendall(line)
                if after is not None:
                    after()
        except OSError:
            pass
        finally:
            self.close()

    def close(self):
        self.closed.set()
        try:
            self.socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


@dataclass
class Active:
    owner: Peer
    index: int
    op: Op
    token: int
    cancelling: bool = False
    cancel_after: float = 0


@dataclass
class Statistics:
    totals: Counter = field(default_factory=Counter)
    observations: Counter = field(default_factory=Counter)
    completions: Counter = field(default_factory=Counter)
    last_event_at: float | None = None
    last_status: dict | None = None
    last_packet: dict | None = None
    last_completion: dict | None = None

    def record(self, event):
        self.last_event_at = time.time()
        if isinstance(event, Packet):
            self.totals["packets"] += 1
            self.totals["payload_bytes"] += len(event.payload)
            self.last_packet = {"at": self.last_event_at, "payload_bytes": len(event.payload),
                                "metadata": encode_metadata(event.metadata)}
        elif isinstance(event, ObservationEvent):
            self.totals["observations"] += 1
            for flag in Observation:
                if event.flags & flag:
                    self.observations[flag.name.lower()] += 1
        elif isinstance(event, Completion):
            self.totals["completions"] += 1
            outcome = Outcome._value2member_map_.get(event.outcome)
            label = outcome.name.lower() if outcome is not None else str(event.outcome)
            self.completions[label] += 1
            self.last_completion = {"at": self.last_event_at, "outcome": label,
                                    "metadata": encode_metadata(event.metadata)}
        else:
            self.totals["extension_events"] += 1

    def status(self, value):
        self.last_status = {"at": time.time(), "state": value.state.name, "metadata": encode_metadata(value.metadata)}


class ManagedDevice:
    """A single worker owns all operations on one firmware Session."""

    def __init__(self, path, opener):
        self.path = path
        self.opener = opener
        self.mailbox = Queue(64)
        self.stopped = Event()
        self.thread = Thread(target=self.run, daemon=True, name=f"radioctld:{path}")
        self.session = None
        self.summary = {"device": str(path), "online": False, "generation": 0, "error": None}
        self.generation = 0
        self.next_token = 0
        self.peers = set()
        self.leases = {}
        self.active = {}
        self.statistics = []

    def submit(self, peer, identifier, method, params):
        try:
            self.mailbox.put_nowait((peer, identifier, method, params))
        except Full:
            peer.reject(identifier, DaemonError("daemon_overloaded", "The device's request queue is full"))

    def run(self):
        retry_at = 0
        while not self.stopped.is_set():
            if time.monotonic() >= retry_at:
                try:
                    with self.opener(self.path) as transport:
                        self.online(transport)
                except (OSError, ValueError) as error:
                    self.summary = {**self.summary, "online": False, "error": str(error)}
                finally:
                    self.session = None
                    for peer in self.peers:
                        peer.close()
                    self.peers.clear()
                    self.leases.clear()
                    self.active.clear()
                retry_at = time.monotonic() + .5
            try:
                peer, identifier, _, _ = self.mailbox.get(timeout=.05)
            except Empty:
                continue
            peer.reject(identifier, DaemonError("device_offline", f"{self.path} is offline"))

    def online(self, transport):
        session = self.session = Session(transport)
        radios = session.negotiate()
        self.generation += 1
        self.statistics = [Statistics() for _ in radios]
        self.summary = {"device": str(self.path), "online": True, "generation": self.generation, "error": None,
                        "identity": session.identity, "abi": session.version, "firmware": session.firmware_version,
                        "radios": [radio.capabilities.name for radio in radios]}
        while not self.stopped.is_set():
            self.prune()
            try:
                job = self.mailbox.get_nowait()
            except Empty:
                job = None
            if job is not None:
                self.handle(*job)
                if session.failed:
                    raise DaemonError("device_offline", "Firmware session was lost")
            for index in range(32):
                timeout = (.025 if job is None else .001) if index == 0 else 0
                event = session.next_event(timeout)
                if event is None:
                    break
                self.publish(event)
        for physical, entry in tuple(self.active.items()):
            if entry.op == Op.TX or entry.cancelling or Op.CANCEL not in self.radio(entry.index).capabilities.operations:
                continue
            try:
                self.cancel_active(physical, entry)
            except Rejected:
                pass
            except OSError:
                break

    def handle(self, peer, identifier, method, params):
        if peer.closed.is_set():
            return
        try:
            if method == "attach":
                self.peers.add(peer)
                result = {**self.summary, "descriptors": [raw.hex() for raw in self.session.descriptors]}
            elif peer not in self.peers:
                raise DaemonError("device_offline", "Attach to the current device generation first")
            elif method == "claim":
                self.claim(peer, self.radio(params["radio"]))
                result = {}
            elif method == "request":
                result = self.request(peer, **params)
            elif method == "cancel":
                result = self.cancel(peer, **params)
            elif method == "subscribe":
                self.radio(params["radio"])
                peer.subscriptions.add(params["radio"])
                result = {}
            else:
                result = self.stats(**params)
        except (OSError, ValueError, TypeError, KeyError) as error:
            peer.reject(identifier, error)
        else:
            peer.respond(identifier, result)

    def radio(self, index):
        if type(index) is not int or not 0 <= index < len(self.session.radios):
            raise DaemonError("invalid_request", "Radio index is outside the advertised set")
        return self.session.radios[index]

    def claim(self, peer, radio):
        if peer.readonly:
            raise DaemonError("read_only", "This client has observational access")
        index, group = radio.index, radio.capabilities.resource_group
        for other, owner in self.leases.items():
            same_resource = other == index or (group is not None and
                             self.radio(other).capabilities.resource_group == group)
            if owner is not peer and same_resource:
                raise DaemonError("busy", "Another client controls this radio or its shared hardware resource")
        self.leases[index] = peer

    def request(self, peer, radio, op, body):
        selected = self.radio(radio)
        caps = selected.capabilities
        if type(op) is not int or type(body) is not str:
            raise DaemonError("invalid_request", "Operation and request body are invalid")
        try:
            op, body = Op(op), bytes.fromhex(body)
        except ValueError as error:
            raise DaemonError("invalid_request", "Unsupported operation or invalid hexadecimal request") from error
        caps.require_operation(op)
        if len(body) > caps.max_request:
            raise DaemonError("invalid_request", "Request exceeds the advertised frame limit")
        if op == Op.TX_POLICY:
            if body != ARM_REQUEST and (len(body) != 1 or not 1 <= body[0] <= caps.max_tx):
                raise DaemonError("invalid_request", "Invalid TX policy request")
            write = body == ARM_REQUEST
        elif op in READ_OPERATIONS:
            valid = body in (b"\x00", b"\x01") if op == Op.READ_CONFIG else not body
            if not valid:
                raise DaemonError("invalid_request", "Invalid read request body")
            write = False
        elif op in WRITE_OPERATIONS:
            write = True
        else:
            raise DaemonError("unsupported_operation", "This operation requires direct access")

        if write:
            self.claim(peer, selected)
            group = caps.resource_group
            active = [entry for entry in self.active.values() if entry.index == radio or
                      (group is not None and self.radio(entry.index).capabilities.resource_group == group)]
            matching_rx = (op == Op.TX and caps.tx_requires_rx and all(
                entry.index == radio and entry.owner is peer and entry.op == Op.RX and not entry.cancelling
                for entry in active))
            if active and not matching_rx:
                raise DaemonError("busy", "Finish the active radio operation before changing its state")

        tracking = None
        if op == Op.CONFIGURE:
            config = self.configuration(caps, body)
            return {"body": bytes((selected.configure(config),)).hex()}
        if op == Op.READ_CONFIG:
            snapshot = selected.read_configuration(effective=bool(body[0]))
            raw = (b"\x00" if snapshot is None else bytes((1, snapshot.identifier)) +
                   caps.encode_configuration(snapshot.configuration))
            return {"body": raw.hex()}
        if op == Op.SLEEP and body:
            raise DaemonError("invalid_request", "Sleep takes no request body")
        if op == Op.ACQUIRE:
            if not body:
                raise DaemonError("invalid_request", "Acquisition requires a configuration")
            length = 1 + sum(field.width for field in caps.family(body[0]).values())
            config = self.configuration(caps, body[:length])
            caps.encode_configuration(config, Op.ACQUIRE)
            tracking = Operation(radio, op, config, None)
        elif op in (Op.RX, Op.TX):
            if op == Op.TX:
                caps.validate_tx(selected.configuration, body)
            elif selected.configuration is not None:
                caps.encode_configuration(selected.configuration, Op.RX)
            elif caps.minor == 2:
                raise ConfigurationError("configuration_unavailable", "Configure the radio before receiving")
            tracking = Operation(radio, op, selected.configuration, selected.configuration_id)

        physical, raw = self.session._request(op, radio, body, operation=tracking)
        result = {"body": raw.hex()}
        if tracking is not None:
            self.next_token += 1
            self.active[physical] = Active(peer, radio, op, self.next_token)
            result["token"] = self.next_token
            self.statistics[radio].totals[f"{op.name.lower()}_started"] += 1
        if op == Op.STATUS:
            self.statistics[radio].status(selected._decode_status(raw))
        return result

    @staticmethod
    def configuration(caps, raw):
        try:
            return caps.decode_configuration(raw)
        except ProtocolError as error:
            raise DaemonError("invalid_request", str(error)) from error

    def cancel(self, peer, radio, token):
        self.radio(radio)
        if peer.readonly:
            raise DaemonError("read_only", "This client has observational access")
        if type(token) is int:
            for physical, entry in self.active.items():
                if (entry.owner, entry.index, entry.token) == (peer, radio, token) and not entry.cancelling:
                    self.cancel_active(physical, entry)
                    return {}
        raise Rejected(Reply.INVALID, Op.CANCEL, radio)

    def cancel_active(self, physical, entry):
        self.radio(entry.index).cancel(physical)
        entry.cancelling = True

    def prune(self):
        self.peers = {peer for peer in self.peers if not peer.closed.is_set()}
        for index, owner in list(self.leases.items()):
            if owner in self.peers:
                continue
            operations = [(physical, entry) for physical, entry in self.active.items()
                          if entry.owner is owner and entry.index == index]
            if not operations:
                self.leases.pop(index)
            for physical, entry in operations:
                if (entry.op == Op.TX or entry.cancelling or time.monotonic() < entry.cancel_after
                        or Op.CANCEL not in self.radio(index).capabilities.operations):
                    continue
                try:
                    self.cancel_active(physical, entry)
                except Rejected as error:
                    if error.status in (Reply.BUSY, Reply.STATE):
                        entry.cancel_after = time.monotonic() + .25
                    else:
                        # A terminal event may already be in the transport queue.
                        entry.cancelling = True

    def publish(self, event):
        self.statistics[event.radio].record(event)
        active = self.active.get(event.token)
        record = pack_event(event, active.token if active is not None else 0)
        for peer in self.peers:
            if event.radio in peer.subscriptions or (active is not None and active.owner is peer):
                peer.queue({"event": record})
        if isinstance(event, Completion):
            self.active.pop(event.token, None)

    def stats(self, radio, fresh=False):
        selected = self.radio(radio)
        if type(fresh) is not bool:
            raise DaemonError("invalid_request", "Fresh must be a boolean")
        stats = self.statistics[radio]
        if fresh:
            stats.status(selected.status())
        return {"device": str(self.path), "radio": radio, "generation": self.generation,
                "sampled_at": time.time(), "source": "daemon-event-cache",
                "counts": {"packets": 0, "payload_bytes": 0, **stats.totals},
                "observations": dict(stats.observations), "completions": dict(stats.completions),
                "last_event_at": stats.last_event_at,
                "last_packet": stats.last_packet, "last_completion": stats.last_completion,
                "hardware_status": None if stats.last_status is None else {
                    **stats.last_status, "source": "fresh" if fresh else "cached"},
                "active": [entry.op.name.lower() for entry in self.active.values() if entry.index == radio],
                "discarded_transport_frames": self.session.discarded_frames}


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        server = self.server
        uid = struct.unpack("3i", self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
        if uid != os.geteuid() or not server.capacity.acquire(blocking=False):
            return
        peer = Peer(self.request)
        with server.peer_lock:
            server.peers.add(peer)
        try:
            while not peer.closed.is_set() and (line := self.rfile.readline(MAX_LINE + 1)):
                identifier = None
                try:
                    request = decode(line)
                    identifier = request.get("id")
                    if (set(request) != {"v", "id", "method", "params"} or type(identifier) is not int
                            or not 0 < identifier < 1 << 53 or type(request["v"]) is not int
                            or request["v"] != VERSION or not isinstance(request["method"], str)
                            or not isinstance(request["params"], dict)):
                        raise DaemonError("invalid_ipc", "Malformed request or unsupported IPC version")
                    server.dispatch(peer, identifier, request["method"], request["params"])
                except (DaemonError, TypeError, KeyError) as error:
                    if identifier is None:
                        break
                    peer.reject(identifier, error)
                    if not line.endswith(b"\n"):
                        break
        except OSError:
            pass
        finally:
            peer.close()
            with server.peer_lock:
                server.peers.discard(peer)
            server.capacity.release()


class DaemonServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def __init__(self, path, devices, *, opener=serial_frames):
        self.path = socket_path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        parent = self.path.parent.lstat()
        if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.geteuid() or parent.st_mode & 0o077:
            raise DaemonError("unsafe_socket_directory", "Use a private socket directory owned by this user (mode 0700)")
        self.peers = set()
        self.peer_lock = Lock()
        self.capacity = BoundedSemaphore(64)
        stable = {candidate.resolve(): candidate for candidate in serial_candidates()}
        requested = [Path(device).absolute() for device in devices]
        paths = [stable.get(path.resolve(), path) for path in requested]
        if not paths or len({path.resolve() for path in paths}) != len(paths):
            raise DaemonError("invalid_request", "Provide one or more distinct physical device paths")
        self.devices = [ManagedDevice(device, opener) for device in paths]
        self.lock = os.open(str(self.path) + ".lock", os.O_CREAT | os.O_RDONLY | os.O_NOFOLLOW, 0o600)
        bound = False
        try:
            try:
                fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise DaemonError("daemon_running", "A daemon already owns this socket") from error
            if self.path.exists() or self.path.is_symlink():
                existing = self.path.lstat()
                if not stat.S_ISSOCK(existing.st_mode) or existing.st_uid != os.geteuid():
                    raise DaemonError("invalid_socket", "The daemon socket path is already in use")
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                    probe.settimeout(1)
                    try:
                        probe.connect(str(self.path))
                    except (FileNotFoundError, ConnectionRefusedError):
                        pass
                    else:
                        raise DaemonError("daemon_running", "A server is answering at the daemon socket path")
                self.path.unlink(missing_ok=True)
            super().__init__(str(self.path), Handler, bind_and_activate=False)
            self.server_bind()
            bound = True
            self.path.chmod(0o600)
            self.server_activate()
        except BaseException:
            if hasattr(self, "socket"):
                super().server_close()
            if bound:
                self.path.unlink(missing_ok=True)
            os.close(self.lock)
            raise
        for device in self.devices:
            device.thread.start()

    def dispatch(self, peer, identifier, method, params):
        if method in ("devices", "stop"):
            if params or peer.device is not None:
                raise DaemonError("invalid_request", "Management requests require a separate connection")
            if method == "devices":
                peer.respond(identifier, [device.summary for device in self.devices])
            else:
                peer.respond(identifier, {}, after=self.shutdown)
            return
        if method not in DEVICE_METHODS:
            raise DaemonError("invalid_request", "Unknown daemon method")
        if method == "attach":
            if (peer.device is not None or set(params) != {"device", "readonly"}
                    or not isinstance(params["device"], str) or type(params["readonly"]) is not bool):
                raise DaemonError("invalid_request", "Invalid attach request")
            path = Path(params["device"]).absolute()
            try:
                endpoint = path.resolve()
                device = next((device for device in self.devices
                               if path == device.path or endpoint == device.path.resolve()), None)
            except (OSError, ValueError, RuntimeError) as error:
                raise DaemonError("invalid_request", "Invalid serial device path") from error
            if device is None:
                raise DaemonError("unmanaged_device", f"{path} is not managed by this daemon")
            peer.device, peer.readonly = device, params["readonly"]
        if peer.device is None:
            raise DaemonError("invalid_request", "Attach to a device first")
        peer.device.submit(peer, identifier, method, params)

    def server_close(self):
        super().server_close()
        with self.peer_lock:
            for peer in self.peers:
                peer.close()
        for device in self.devices:
            device.stopped.set()
        for device in self.devices:
            device.thread.join(timeout=3)
        self.path.unlink(missing_ok=True)
        os.close(self.lock)


def run_daemon(devices, path=None):
    with DaemonServer(path, devices) as server:
        LOG.info("Listening on %s", server.path)
        # Signal callbacks run in the serving thread. Return from that loop
        # before closing sockets and joining workers.
        def terminate(_number, _frame):
            raise KeyboardInterrupt

        manage_signals = current_thread() is main_thread()
        previous = signal.signal(signal.SIGTERM, terminate) if manage_signals else None
        try:
            server.serve_forever(poll_interval=.1)
        finally:
            if manage_signals:
                signal.signal(signal.SIGTERM, previous)


def main():
    parser = argparse.ArgumentParser(prog="radioctld", description=__doc__)
    parser.add_argument("--device", action="append", required=True, help="manage a serial device path (repeatable)")
    parser.add_argument("--socket", help="private Unix socket path")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        run_daemon(args.device, args.socket)
    except KeyboardInterrupt:
        pass
    except OSError as error:
        parser.exit(1, f"radioctld: {error}\n")


if __name__ == "__main__":
    main()
