import contextlib
import io
import json
import os
from pathlib import Path
import pty
import select
import socket
import subprocess
import sys
import struct
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Thread
import unittest
from unittest.mock import patch

from radioctl import Configuration, Op, Outcome, Packet, Rejected, State
from radioctl.abi import EventCode, Frame, Kind, Reply, tlv
from radioctl.apps.cli import main
from radioctl.capabilities import ConfigurationError, make_descriptor, read_descriptor
from radioctl.daemon import DaemonServer
from radioctl.daemon_client import Connection, DaemonSession
from radioctl.ipc import DaemonError, MAX_LINE
from radioctl.sim.virtual import VirtualDevice, VirtualTransport, lora
from radioctl.transport import ResourceBusy, serial_frames
from radioctl.tx_policy import ARM_REQUEST, AirtimePolicy, DETAIL_RETRY_MS


CONFIG = Configuration(1, {1: 868100000, 2: 125000, 3: 7, 4: 5, 5: 18, 6: 8})
ACQUIRE = {1: 250, 2: 2, 3: 22, 4: 10}


class PacedVirtualTransport(VirtualTransport):
    def receive(self, deadline):
        if self.connected and not self.pending:
            time.sleep(min(.002, max(0, deadline - time.monotonic())))
        return super().receive(deadline)


class AirtimeDevice(VirtualDevice):
    def __init__(self):
        caps = read_descriptor(lora(restricted=True).descriptors[0])
        descriptor = make_descriptor(
            "Policy test", 255, 32, {key: fields.values() for key, fields in caps.families.items()},
            {**{key: fields.values() for key, fields in caps.operations.items()}, Op.TX_POLICY: ()},
            tx_fixed=CONFIG, tx_limits=(0, 0), tx_requires_rx=True,
            tx_airtime=AirtimePolicy("test-policy", 868000000, 869000000, 10, 3600000, 3600000, 10, 40),
        )
        super().__init__(descriptor, model="restricted")
        self.armed = False
        self.deferred = True

    def handle(self, raw):
        request = Frame.decode(raw)
        if request.code == Op.TX_POLICY:
            if request.body == ARM_REQUEST:
                self.armed = True
            status = struct.pack("<BHIB", self.armed, 0, 0, 0 if request.body == ARM_REQUEST else 8)
            return [Frame(Kind.REPLY, request.token, request.code, request.radio, bytes((Reply.OK,)) + status)]
        if request.code == Op.TX and (not self.armed or self.deferred):
            result = Reply.WAIT if self.armed else Reply.POLICY
            detail = tlv(DETAIL_RETRY_MS, struct.pack("<I", 125)) if self.armed else b""
            return [Frame(Kind.REPLY, request.token, request.code, request.radio, bytes((result,)) + detail)]
        return super().handle(raw)


class DaemonTest(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.path = self.root / "control.sock"
        self.device_path = self.root / "radio"

    def eventually(self, callback):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            result = callback()
            if result:
                return result
            time.sleep(.01)
        self.fail("Condition did not become true")

    def start(self, opener, paths=None):
        try:
            server = DaemonServer(self.path, paths or [self.device_path], opener=opener)
        except PermissionError as error:
            self.skipTest(f"Unix socket bind unavailable: {error}")
        self.stack.enter_context(server)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
        thread.start()

        def shutdown():
            server.shutdown()
            thread.join(2)

        self.stack.callback(shutdown)
        self.eventually(lambda: all(device.summary["online"] for device in server.devices))
        return server

    def virtual(self, model="lora-scan", device=None):
        transport = PacedVirtualTransport(device or VirtualDevice(model=model))
        server = self.start(lambda path: contextlib.nullcontext(transport))
        return transport, server

    def client(self, *, readonly=False, path=None):
        connection = self.stack.enter_context(Connection(self.path))
        session = DaemonSession(connection, path or self.device_path, readonly=readonly)
        session.negotiate()
        return session

    def test_pty_ownership_cached_stats_and_fanout(self):
        master, slave = pty.openpty()
        self.stack.callback(os.close, master)
        self.stack.callback(os.close, slave)
        path = os.ttyname(slave)
        alias = self.root / "stable-device"
        alias.symlink_to(path)
        firmware = VirtualDevice(model="lora-scan")
        stop = Event()
        self.stack.enter_context(patch("radioctl.transport.fcntl.ioctl"))

        def firmware_loop():
            pending = b""
            while not stop.is_set():
                if not select.select([master], [], [], .02)[0]:
                    continue
                pending += os.read(master, 4096)
                while b"\n" in pending:
                    line, pending = pending.split(b"\n", 1)
                    for frame in firmware.handle(bytes.fromhex(line[1:].decode())):
                        encoded = b"@" + frame.encode().hex().encode() + b"\r\n"
                        os.write(master, encoded[:3])
                        os.write(master, encoded[3:])

        peer = Thread(target=firmware_loop, daemon=True)
        peer.start()

        def stop_firmware():
            stop.set()
            peer.join(1)

        self.stack.callback(stop_firmware)
        self.start(serial_frames, [alias])
        with self.assertRaises(ResourceBusy), serial_frames(path):
            self.fail("Direct open bypassed daemon ownership")

        reader = self.client(readonly=True, path=alias)
        competing = self.client(path=path)
        owner = self.client(path=alias)
        reader.subscribe(0)
        competing.subscribe(0)
        radio, = owner.radios
        radio.configure(CONFIG)
        token = radio.receive()
        for session in (owner, reader, competing):
            event = session.next_event(1)
            self.assertIsInstance(event, Packet)
            self.assertEqual((event.token, event.payload, event.configuration), (token, firmware.next_payload, CONFIG))
        self.assertIsNone(reader.statistics(0)["hardware_status"])
        snapshot = reader.statistics(0, fresh=True)
        self.assertEqual(snapshot["hardware_status"]["source"], "fresh")
        self.assertEqual(snapshot["counts"]["packets"], 1)
        self.assertEqual(snapshot["last_packet"]["payload_bytes"], len(firmware.next_payload))
        self.assertEqual(snapshot["active"], ["rx"])
        self.assertEqual(reader.statistics(0)["hardware_status"]["source"], "cached")
        self.assertEqual(reader.radios[0].status().state, State.RX)
        with self.assertRaisesRegex(DaemonError, "Another client"):
            competing.radios[0].configure(CONFIG)
        with self.assertRaisesRegex(DaemonError, "observational"):
            reader.radios[0].configure(CONFIG)
        with self.assertRaises(Rejected):
            competing.radios[0].cancel(token)
        radio.cancel(token)
        for session in (owner, reader, competing):
            self.assertEqual(session.next_event(1).outcome, Outcome.CANCELLED)

    def test_scan_events_and_lease_survive_between_visits(self):
        self.virtual()
        owner = self.client()
        reader = self.client()
        reader.subscribe(0)
        radio, = owner.radios
        token = radio.acquire(CONFIG, ACQUIRE)
        observed = [reader.next_event(1) for _ in range(3)]
        self.assertEqual([event.token for event in observed], [token] * 3)
        self.assertIsInstance(observed[1], Packet)
        self.assertEqual(observed[2].outcome, Outcome.FRAME)
        self.assertEqual(reader.statistics(0)["counts"]["packets"], 1)
        with self.assertRaisesRegex(DaemonError, "Another client"):
            reader.radios[0].configure(CONFIG)

    def test_disconnecting_one_owner_cancels_only_its_radio(self):
        transport, _ = self.virtual(model="legacy")
        first = self.client()
        second = self.client()
        first_config = Configuration(2, {1: 433500000, 20: 38400, 21: 12000})
        first.radios[0].configure(first_config)
        second.radios[1].configure(first_config)
        first.radios[0].receive()
        second_token = second.radios[1].receive()
        self.assertEqual(second.next_event(1).token, second_token)
        first.transport.socket.shutdown(2)
        self.eventually(lambda: 0 not in transport.device.operations)
        self.assertEqual(second.radios[1].status().state, State.RX)
        self.assertEqual(second.statistics(1)["active"], ["rx"])

    def test_independent_devices_and_concurrent_request_correlation(self):
        first, second = self.root / "one", self.root / "two"
        links = {first: PacedVirtualTransport(VirtualDevice(model="lora")),
                 second: PacedVirtualTransport(VirtualDevice(model="lora"))}
        self.start(lambda path: contextlib.nullcontext(links[path]), [first, second])
        controller = self.client(path=second)
        controller.radios[0].configure(CONFIG)
        controller.radios[0].receive()

        def check(path, expected):
            with Connection(self.path) as connection:
                session = DaemonSession(connection, path, readonly=True)
                radio, = session.negotiate()
                for _ in range(8):
                    self.assertEqual(radio.status().state, expected)

        with ThreadPoolExecutor(max_workers=8) as pool:
            checks = [pool.submit(check, first if i % 2 else second, State.IDLE if i % 2 else State.RX)
                      for i in range(8)]
            for check_result in checks:
                check_result.result(timeout=5)

    def test_transport_loss_requires_reattach_and_reconnects(self):
        first = PacedVirtualTransport(VirtualDevice(model="lora"))
        second = PacedVirtualTransport(VirtualDevice(model="lora"))
        selected = [first]

        @contextlib.contextmanager
        def opener(_):
            if selected[0] is None:
                raise FileNotFoundError("simulated USB removal")
            yield selected[0]

        server = self.start(opener)
        session = self.client()
        session.radios[0].configure(CONFIG)
        session.radios[0].receive()
        session.next_event(1)
        selected[0] = None
        first.connected = False
        with self.assertRaises(DaemonError):
            session.next_event(2)
        self.eventually(lambda: not server.devices[0].summary["online"])
        selected[0] = second
        self.eventually(lambda: server.devices[0].summary["online"])
        new = self.client()
        self.assertEqual(new.statistics(0)["generation"], 2)
        self.assertEqual(new.radios[0].status().state, State.IDLE)
        self.assertEqual(second.device.operations, {})

    def test_slow_subscriber_does_not_hold_up_hardware(self):
        transport, server = self.virtual()
        slow = self.client(readonly=True)
        slow.subscribe(0)
        fast = self.client()
        radio, = fast.radios
        radio.configure(CONFIG)
        radio.receive()
        fast.next_event(1)
        firmware = transport.device
        firmware.next_payload = bytes(255)
        physical = firmware.operations[0]
        frame = Frame(Kind.EVENT, physical, EventCode.PACKET, 0, firmware.packet_body(0, firmware.configuration[0][0]))
        for _ in range(32):
            transport.pending.extend([frame.encode()] * 16)
            for _ in range(16):
                self.assertIsInstance(fast.next_event(1), Packet)
        self.eventually(lambda: len(server.devices[0].peers) == 1)
        self.assertEqual(radio.status().state, State.RX)
        self.assertEqual(fast.statistics(0)["counts"]["packets"], 513)

    def test_malformed_ipc_and_refused_mutations_leave_daemon_available(self):
        self.virtual()
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        for line in (b"not json\n", b" " * (MAX_LINE + 1)):
            with Connection(self.path) as broken:
                broken.socket.sendall(line)
                with self.assertRaises(DaemonError):
                    broken.receive(time.monotonic() + 2)
        with Connection(self.path) as invalid:
            invalid.socket.sendall(b'{"v":9,"id":1,"method":"devices","params":{}}\n')
            self.assertEqual(invalid.receive(time.monotonic() + 2)["error"]["code"], "invalid_ipc")
        with Connection(self.path) as connection:
            self.assertTrue(connection.request("devices")[0]["online"])
        reader = self.client()
        with self.assertRaises(DaemonError):
            reader.call("request", op=Op.STATUS, radio=0, body="not hex")
        self.assertEqual(reader.radios[0].status().state, State.IDLE)

    def test_tx_policy_wait_and_packet_limits_stay_in_firmware(self):
        firmware = AirtimeDevice()
        self.virtual(device=firmware)
        observer = self.client(readonly=True)
        owner = self.client()
        radio, = owner.radios
        with self.assertRaisesRegex(DaemonError, "observational"):
            observer.radios[0].tx_policy(arm=True)
        self.assertFalse(observer.radios[0].tx_policy(4).armed)
        radio.configure(CONFIG)
        radio.receive()
        owner.next_event(1)
        with self.assertRaises(ConfigurationError):
            radio.transmit(bytes(33))
        with self.assertRaises(Rejected) as denied:
            radio.transmit(b"test")
        self.assertEqual(denied.exception.code, "firmware_policy")
        self.assertEqual(firmware.transmitted, [])

        owner.transport.socket.shutdown(2)
        self.eventually(lambda: 0 not in firmware.operations)
        new = self.client()
        radio, = new.radios
        radio.tx_policy(arm=True)
        radio.configure(CONFIG)
        radio.receive()
        new.next_event(1)
        with self.assertRaises(Rejected) as deferred:
            radio.transmit(b"test")
        self.assertEqual(deferred.exception.code, "airtime_deferred")
        self.assertEqual(deferred.exception.details["retry_ms"], 125)
        firmware.deferred = False
        token = radio.transmit(b"test")
        self.assertEqual(new.wait_completion(0, token).outcome, Outcome.SENT)
        self.assertEqual(firmware.transmitted, [(0, b"test")])

    def test_cli_automatically_routes_to_daemon_and_explicit_direct_stays_direct(self):
        self.virtual()
        output = io.StringIO()
        with (patch.dict(os.environ, RADIOCTL_SOCKET=str(self.path)), contextlib.redirect_stdout(output),
              patch("radioctl.apps.cli.serial_frames", side_effect=AssertionError("unexpected direct open"))):
            main(["status", "--device", str(self.device_path)])
            main(["stats", "--device", str(self.device_path), "--json"])
        status, stats = map(json.loads, output.getvalue().splitlines())
        self.assertEqual(status["state"], "IDLE")
        self.assertEqual(stats["hardware_status"]["source"], "cached")

        output = io.StringIO()
        with (patch.dict(os.environ, RADIOCTL_SOCKET=str(self.path)), contextlib.redirect_stdout(output),
              patch("radioctl.apps.cli.serial_frames", return_value=contextlib.nullcontext(VirtualTransport())) as opened):
            main(["capabilities", "--device", str(self.device_path), "--direct"])
        opened.assert_called_once()
        self.assertIn("Virtual FSK", output.getvalue())

    def test_cli_subscriber_and_management_stop(self):
        transport, server = self.virtual()
        owner = self.client()
        radio, = owner.radios
        radio.configure(CONFIG)
        token = radio.receive()
        owner.next_event(1)

        output = io.StringIO()

        def packet():
            self.eventually(lambda: any(0 in peer.subscriptions for peer in server.devices[0].peers))
            physical = transport.device.operations[0]
            body = transport.device.packet_body(0, transport.device.configuration[0][0])
            transport.pending.append(Frame(Kind.EVENT, physical, EventCode.PACKET, 0, body).encode())

        with ThreadPoolExecutor(max_workers=1) as pool, contextlib.redirect_stdout(output):
            emitter = pool.submit(packet)
            main(["subscribe", "--socket", str(self.path), "--device", str(self.device_path),
                  "--once", "--seconds", "2"])
            emitter.result(timeout=3)
        self.assertEqual(json.loads(output.getvalue())["token"], token)
        self.assertEqual(owner.radios[0].status().state, State.RX)
        main(["daemon", "stop", "--socket", str(self.path)])

    def test_required_daemon_commands_never_fall_back_to_serial(self):
        with (patch.dict(os.environ, RADIOCTL_SOCKET=str(self.path)), contextlib.redirect_stderr(io.StringIO()),
              patch("radioctl.apps.cli.serial_frames", side_effect=AssertionError("unexpected direct open")),
              self.assertRaises(SystemExit) as error):
            main(["stats", "--device", str(self.device_path)])
        self.assertEqual(error.exception.code, 1)

    def test_rejected_daemon_commands_leave_capture_paths_available(self):
        self.virtual()
        raw = self.root / "raw.bin"
        log = self.root / "events.jsonl"
        args = ["rx", "--socket", str(self.path), "--device", str(self.device_path)]
        with contextlib.redirect_stderr(io.StringIO()) as stderr, self.assertRaises(SystemExit):
            main([*args, "--raw", str(raw), "--log", str(log)])
        self.assertIn("Raw serial capture requires --direct", stderr.getvalue())
        self.assertFalse(raw.exists())
        self.assertFalse(log.exists())

        owner = self.client()
        owner.radios[0].configure(CONFIG)
        owner.radios[0].receive()
        owner.next_event(1)
        with contextlib.redirect_stderr(io.StringIO()) as stderr, self.assertRaises(SystemExit):
            main([*args, "--log", str(log)])
        self.assertIn("Another client controls", stderr.getvalue())
        self.assertFalse(log.exists())

    def test_daemon_sigterm_cleans_up_the_socket(self):
        with socket.socket(socket.AF_UNIX) as probe:
            try:
                probe.bind(str(self.root / "probe.sock"))
            except PermissionError as error:
                self.skipTest(f"Unix socket bind unavailable: {error}")
        with subprocess.Popen(
            [sys.executable, "-B", "-m", "radioctl.daemon", "--socket", str(self.path),
             "--device", str(self.device_path)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ) as daemon:
            try:
                def answering():
                    try:
                        with Connection(self.path) as connection:
                            return connection.request("devices")
                    except (FileNotFoundError, ConnectionRefusedError):
                        return None

                self.eventually(answering)
                daemon.terminate()
                self.assertEqual(daemon.wait(timeout=3), 0)
                self.assertFalse(self.path.exists())
            finally:
                self.wait_process(daemon)

    @staticmethod
    def wait_process(process):
        if process.poll() is None:
            process.kill()
        process.wait(timeout=2)
