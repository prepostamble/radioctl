"""Socket-backed Session and Radio adapters for radioctld."""

from contextlib import contextmanager
import errno
from pathlib import Path
import select
import socket
import time

from .abi import Incompatible, Op
from .capabilities import ConfigurationError, read_descriptor
from .ipc import DaemonError, MAX_LINE, VERSION, decode, encode, socket_path, unpack_event
from .session import Completion, Radio, Rejected, Session


class Connection:
    """One outstanding request per client, with interleaved event delivery."""

    def __init__(self, path):
        self.path = socket_path(path)
        self.socket = None
        self.pending = bytearray()
        self.next_id = 0

    def __enter__(self):
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.settimeout(3)
        try:
            self.socket.connect(str(self.path))
        except BaseException:
            self.socket.close()
            raise
        return self

    def __exit__(self, *_):
        self.socket.close()

    def receive(self, deadline):
        while True:
            end = self.pending.find(b"\n")
            if end >= 0:
                message = decode(bytes(self.pending[:end + 1]))
                del self.pending[:end + 1]
                return message
            if len(self.pending) >= MAX_LINE:
                raise DaemonError("invalid_ipc", "Oversized daemon message")
            remaining = None if deadline is None else max(0, deadline - time.monotonic())
            if not select.select([self.socket], [], [], remaining)[0]:
                return None
            chunk = self.socket.recv(min(16384, MAX_LINE - len(self.pending)))
            if not chunk:
                raise DaemonError("daemon_disconnected", "Daemon connection closed. Reconnect to start a new session.")
            self.pending.extend(chunk)

    def request(self, method, *, on_event=None, **params):
        self.next_id += 1
        self.socket.sendall(encode({"v": VERSION, "id": self.next_id, "method": method, "params": params}))
        deadline = time.monotonic() + 10
        while (message := self.receive(deadline)) is not None:
            if "event" in message and on_event is not None:
                on_event(message["event"])
                continue
            if message.get("id") != self.next_id:
                raise DaemonError("invalid_ipc", "Unexpected daemon response identifier")
            if "error" in message:
                error = message["error"]
                if "reply" in error:
                    reply = error["reply"]
                    raise Rejected(reply["status"], reply["op"], reply["radio"], bytes.fromhex(reply["body"]))
                cls = ConfigurationError if error.get("configuration") else DaemonError
                raise cls(error["code"], error["message"], **error.get("details", {}))
            return message["result"]
        raise TimeoutError("Daemon request timed out. Reconnect before issuing more commands.")


class DaemonRadio(Radio):
    def cancel(self, token):
        self.session.call("cancel", radio=self.index, token=token)


class DaemonSession(Session):
    """Use the normal Radio APIs over a daemon-owned firmware session."""

    def __init__(self, connection, device, *, readonly=False, max_minor=2):
        super().__init__(connection, max_minor=max_minor)
        self.device = str(Path(device).absolute())
        self.readonly = readonly

    def call(self, method, **params):
        if self.failed:
            raise DaemonError("daemon_disconnected", "Daemon session lost. Reconnect to continue.")
        try:
            return self.transport.request(method, on_event=self._push, **params)
        except (ConfigurationError, Rejected):
            raise
        except DaemonError as error:
            if error.code not in ("device_offline", "unmanaged_device", "busy", "read_only",
                                  "invalid_request", "unsupported_operation", "daemon_overloaded"):
                self.failed = True
                self.transport.socket.close()
            raise
        except OSError:
            self.failed = True
            self.transport.socket.close()
            raise

    def negotiate(self):
        if self.version is None:
            info = self.call("attach", device=self.device, readonly=self.readonly)
            version = tuple(info["abi"])
            if version[0] != 1 or version[1] > self.max_minor:
                raise Incompatible("Daemon ABI view is incompatible with this client")
            self.identity, self.version = info["identity"], version
            self.firmware_version = tuple(info["firmware"])
            self.descriptors = tuple(bytes.fromhex(value) for value in info["descriptors"])
            self.radios = tuple(DaemonRadio(self, index, read_descriptor(raw, minor=version[1]))
                                for index, raw in enumerate(self.descriptors))
        return self.radios

    def _request(self, op, radio, data=b"", timeout=2, operation=None):
        if op == Op.CANCEL:
            raise DaemonError("invalid_request", "Use DaemonRadio.cancel() with an IPC operation token")
        reply = self.call("request", radio=radio, op=int(op), body=data.hex())
        token = reply.get("token")
        if operation is not None and token is not None:
            self._operations[token] = operation
        return token, bytes.fromhex(reply["body"])

    def _push(self, record):
        if len(self.events) >= 256:
            raise DaemonError("subscriber_overflow", "Client event queue is full")
        event = unpack_event(record)
        if isinstance(event, Completion):
            self._operations.pop(event.token, None)
        self.events.append(event)

    def next_event(self, timeout=None):
        if self.events:
            return self.events.popleft()
        if self.failed:
            raise DaemonError("daemon_disconnected", "Daemon session lost. Reconnect to continue.")
        deadline = None if timeout is None else time.monotonic() + timeout
        try:
            message = self.transport.receive(deadline)
            if message is None:
                return None
            self._push(message["event"])
            return self.events.popleft()
        except (OSError, ValueError, KeyError):
            self.failed = True
            self.transport.socket.close()
            raise

    def claim(self, index):
        self.call("claim", radio=index)

    def subscribe(self, index):
        self.call("subscribe", radio=index)

    def statistics(self, index, *, fresh=False):
        return self.call("stats", radio=index, fresh=fresh)


@contextmanager
def managed_session(device, path=None, *, readonly=False):
    """Yield a negotiated proxy, or None when an optional socket/device is absent."""
    connection = Connection(path)
    if path is None and not connection.path.exists():
        yield None
        return
    try:
        connection.__enter__()
    except OSError as error:
        if path is not None or error.errno not in (errno.ENOENT, errno.ECONNREFUSED):
            raise
        yield None
        return
    try:
        session = DaemonSession(connection, device, readonly=readonly)
        try:
            session.negotiate()
        except DaemonError as error:
            if path is not None or error.code != "unmanaged_device":
                raise
            yield None
        else:
            yield session
    finally:
        connection.__exit__(None, None, None)
