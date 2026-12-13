import contextlib
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from RNS.Interfaces.Interface import Interface

from RadioctlInterface import Framing, HEADER, MTU, RadioLink
from radioctl.abi import EventCode, Frame, Kind, Metadata, Op, Reply, tlv
from radioctl.capabilities import make_descriptor, read_descriptor
from radioctl.daemon import DaemonServer
from radioctl.sim.virtual import VirtualDevice, VirtualTransport, lora
from radioctl.tx_policy import AirtimePolicy, DETAIL_RETRY_MS


LAB = Path(__file__).parent


class FramingTest(unittest.TestCase):
    def test_reorders_and_deduplicates_maximum_datagram(self):
        framing = Framing(0x7A31, 32, 60)
        data = bytes(range(256)) * 2 + bytes(MTU - 512)
        fragments = list(framing.encode(data))
        self.assertEqual(len(fragments), 29)
        self.assertEqual(max(map(len, fragments)), 32)
        self.assertIsNone(framing.receive(fragments[-1], 0))
        self.assertIsNone(framing.receive(fragments[-1], 1))
        self.assertTrue(all(framing.receive(frame, 2) is None for frame in reversed(fragments[1:-1])))
        self.assertEqual(framing.receive(fragments[0], 3), data)
        self.assertTrue(all(framing.receive(frame, 4) is None for frame in fragments))

    def test_invalid_fragments_cannot_complete_an_assembly(self):
        framing = Framing(0x7A31, 32, 3)
        data = b"fragmented Reticulum datagram"
        first, last = framing.encode(data)
        wrong_link = bytearray(first)
        wrong_link[2] ^= 1
        self.assertIsNone(framing.receive(wrong_link, 0))
        self.assertIsNone(framing.receive(first[:-1], 0))
        self.assertIsNone(framing.receive(first, 0))
        corrupt = last[:-1] + bytes((last[-1] ^ 1,))
        self.assertIsNone(framing.receive(corrupt, 1))
        self.assertIsNone(framing.receive(first, 2))
        self.assertIsNone(framing.receive(last, 5))
        self.assertEqual(framing.receive(first, 6), data)

    def test_partial_storage_is_bounded(self):
        framing = Framing(1, 32, 3)
        for _ in range(40):
            framing.receive(framing.encode(bytes(40))[0], 0)
        self.assertEqual(len(framing.pending), 32)
        impossible = HEADER.pack(b"R\x01", 1, b"abcdef", 0, 255) + bytes(20)
        self.assertIsNone(framing.receive(impossible, 2))
        self.assertEqual(len(framing.pending), 32)
        framing.receive(framing.encode(bytes(40))[0], 3)
        self.assertEqual(len(framing.pending), 1)


class SimRadio(VirtualDevice):
    def __init__(self, *, tx_requires_rx=False, quiet_ms=0):
        base = read_descriptor(lora(restricted=True).descriptors[0])
        operations = {key: schema.values() for key, schema in base.operations.items()}
        airtime = None
        if not quiet_ms:
            operations[Op.TX_POLICY] = ()
            airtime = AirtimePolicy("test", 868000000, 869000000, 10, 3600000, 3600000, 10, 40)
        descriptor = make_descriptor(
            "Adapter test", 255, 32, {key: schema.values() for key, schema in base.families.items()},
            operations, (Metadata.CONFIG_ID, Metadata.CRC_OK),
            tx_fixed=base.tx_fixed, tx_limits=(quiet_ms, 0), tx_requires_rx=tx_requires_rx,
            tx_airtime=airtime,
        )
        super().__init__(descriptor, model="restricted")
        self.tx_allowed = True
        self.armed = True
        self.policy_until = 0
        self.deferred = []
        self.attempts = []
        self.queries = []
        self.on_air = lambda packet: None
        self.rx_starts = 0
        self.lose_completion = False

    def handle(self, raw):
        request = Frame.decode(raw)

        def reply(result, body):
            return [Frame(Kind.REPLY, request.token, request.code, request.radio, bytes((result,)) + body)]

        if request.code == Op.TX_POLICY:
            self.queries.append(request.body)
            retry = max(0, int((self.policy_until - time.monotonic()) * 1000))
            return reply(Reply.OK, struct.pack("<BHIB", self.armed, 0, retry, 5))
        if request.code == Op.TX:
            self.attempts.append(time.monotonic())
            if self.deferred:
                delay = self.deferred.pop(0)
                return reply(Reply.WAIT, tlv(DETAIL_RETRY_MS, struct.pack("<I", delay)))
            # Model the advertised guard allowing a new attempt once the host or
            # firmware has waited. Timing is also checked against attempts.
            self.tx_allowed = True
        before = len(self.transmitted)
        result = super().handle(raw)
        if request.code == Op.RX and request.radio in self.operations:
            self.rx_starts += 1
        if len(self.transmitted) > before:
            self.on_air(self.transmitted[-1][1])
            if self.lose_completion:
                result = [frame for frame in result if frame.kind != Kind.EVENT]
        return result


class SimTransport(VirtualTransport):
    def receive(self, deadline):
        if self.connected and not self.pending:
            time.sleep(min(.002, max(0, deadline - time.monotonic())))
        return super().receive(deadline)

    def inject(self, payload, *, crc_ok=True):
        # Put the simulated packet on the current continuous RX operation.
        token = self.device.operations.get(0)
        if token is not None:
            identifier = self.device.configuration[0][0]
            meta = bytes((Metadata.CONFIG_ID, 1, identifier, Metadata.CRC_OK, 1, int(crc_ok)))
            body = struct.pack("<HB", len(payload), len(meta)) + meta + payload
            self.pending.append(Frame(Kind.EVENT, token, EventCode.PACKET, 0, body).encode())


class IntegrationTest(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.profile = self.root / "phy.json"
        self.profile.write_text((LAB / "reticulum-lab.json").read_text().replace("869.525", "868.100"))
        self.socket = self.root / "control.sock"
        self.paths = {self.root / "one": SimTransport(SimRadio(tx_requires_rx=True)),
                      self.root / "two": SimTransport(SimRadio(quiet_ms=150))}
        self.server = self.stack.enter_context(DaemonServer(
            self.socket, self.paths, opener=lambda path: contextlib.nullcontext(self.paths[Path(path)]),
        ))
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()
        self.stack.callback(self.stop_server)
        self.until(lambda: all(entry.summary["online"] for entry in self.server.devices))

    def stop_server(self):
        self.server.shutdown()
        self.server_thread.join(2)

    def until(self, check, timeout=3):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if check():
                return
            time.sleep(.005)
        self.fail("Condition did not become true")

    def adapter(self, path, **settings):
        received = []

        class Endpoint:
            online = False
            txb = 0
            process_incoming = staticmethod(received.append)

        config = Interface.get_config_obj(
            {"name": path.name, "device": str(path), "socket": str(self.socket),
             "profile": str(self.profile), "network": "7a31", **settings})
        endpoint = Endpoint()
        link = RadioLink(endpoint, config)
        endpoint.process_outgoing = link.enqueue
        worker = threading.Thread(target=link.run, daemon=True)
        worker.start()
        self.stack.callback(self.detach, link, worker)
        self.until(lambda: endpoint.online)
        return endpoint, received

    def detach(self, link, worker):
        link.stop.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())

    def test_bidirectional_transfer_deferred_tx_and_continuous_rx(self):
        (left, tx), (right, rx) = self.paths.items()
        a, inbox_a = self.adapter(left, allow_tx="yes")
        b, inbox_b = self.adapter(right, allow_tx="yes")
        # Delay the first transmission both via the policy query and via a
        # race where the device subsequently rejects submission with WAIT.
        tx.device.policy_until = time.monotonic() + .1
        tx.device.deferred = [180]
        tx.device.on_air = rx.inject
        rx.device.on_air = tx.inject
        payload = bytes(range(40))
        a.process_outgoing(payload)
        self.until(lambda: len(tx.device.attempts) == 1)
        framing = Framing(0x7A31, 32, 120)
        tx.inject(framing.encode(b"bad CRC")[0], crc_ok=False)
        tx.inject(framing.encode(b"listening")[0])
        self.until(lambda: inbox_a == [b"listening"])
        self.until(lambda: inbox_b == [payload])
        self.assertEqual(tx.device.rx_starts, 1)
        self.assertGreaterEqual(tx.device.attempts[0], tx.device.policy_until - .002)
        self.assertGreaterEqual(tx.device.attempts[1] - tx.device.attempts[0], .18)
        self.assertEqual(len(tx.device.transmitted), 3)
        b.process_outgoing(payload)
        self.until(lambda: inbox_a == [b"listening", payload] and rx.device.rx_starts == 4)
        for first, second in zip(rx.device.attempts, rx.device.attempts[1:]):
            self.assertGreaterEqual(second - first, .15)
        self.assertEqual(a.txb, len(payload))
        self.until(lambda: b.txb == len(payload))
        self.assertTrue(all(len(query) == 1 for query in tx.device.queries + rx.device.queries))

    def test_receive_only_and_closed_firmware_gate(self):
        (left, tx), (right, rx) = self.paths.items()
        a, _ = self.adapter(left, allow_tx="yes")
        b, _ = self.adapter(right, allow_tx="yes", outgoing="no")
        tx.device.armed = False
        a.process_outgoing(b"closed")
        b.process_outgoing(b"receive only")
        self.until(lambda: tx.device.queries)
        self.assertFalse(rx.device.queries)
        self.assertFalse(tx.device.attempts or rx.device.attempts)
        self.assertTrue(a.online and b.online)

    def test_uncertain_completion_stops_without_retransmitting(self):
        (left, tx), _ = self.paths.items()
        a, _ = self.adapter(left, allow_tx="yes", tx_timeout=1)
        tx.device.lose_completion = True
        a.process_outgoing(b"first")
        a.process_outgoing(b"second")
        self.until(lambda: not a.online)
        self.assertEqual(len(tx.device.attempts), 1)
        self.assertEqual(a.txb, 0)

    def reticulum_config(self, path, outgoing):
        config_dir = self.root / f"rns-{path.name}"
        config_dir.mkdir()
        interfaces = config_dir / "interfaces"
        interfaces.mkdir()
        (interfaces / "RadioctlInterface.py").write_bytes((LAB / "RadioctlInterface.py").read_bytes())
        config = (LAB / "reticulum-config.example").read_text()
        config = config.replace("/dev/ttyACM0", str(path))
        config = config.replace("~/.config/radioctl/reticulum-lab.json", str(self.profile))
        if outgoing:
            config = config.replace("outgoing = no", "outgoing = yes").replace("allow_tx = no", "allow_tx = yes")
        config += f"    socket = {self.socket}\n"
        (config_dir / "config").write_text(config)
        return config_dir

    def stop_process(self, process):
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=3)

    def test_real_reticulum_loads_interface_and_delivers_packet(self):
        (left, tx), (right, rx) = self.paths.items()
        tx.device.on_air = rx.inject
        sender_config = self.reticulum_config(left, outgoing=True)
        receiver_config = self.reticulum_config(right, outgoing=False)
        script = """
from pathlib import Path
import sys
from threading import Event
import time
import RNS

RNS.Reticulum(configdir=sys.argv[1])
interface, = RNS.Transport.interfaces
sender = sys.argv[2] == "send"
assert interface.IN and interface.OUT == sender
until = time.monotonic() + 4
while not interface.online and time.monotonic() < until:
    time.sleep(.01)
assert interface.online
payload = bytes(range(48))
if sender:
    identity = RNS.Identity(create_keys=False)
    identity.load_public_key(Path(sys.argv[3]).read_bytes())
    assert identity.hash is not None
    target = RNS.Destination(identity, RNS.Destination.OUT, RNS.Destination.SINGLE, "radioctl", "lab")
    assert RNS.Packet(target, payload, create_receipt=False).send() is not False
    while not interface.txb and time.monotonic() < until:
        time.sleep(.01)
    assert interface.txb > len(payload)
else:
    identity = RNS.Identity()
    target = RNS.Destination(identity, RNS.Destination.IN, RNS.Destination.SINGLE, "radioctl", "lab")
    received = []
    ready = Event()
    def packet(data, _):
        received.append(data)
        ready.set()
    target.set_packet_callback(packet)
    key = Path(sys.argv[1], "peer-key")
    key.write_bytes(identity.get_public_key())
    key.rename(sys.argv[3])
    assert ready.wait(5) and received == [payload], received
interface.detach()
interface.worker.join(2)
assert not interface.worker.is_alive()
"""
        command = [sys.executable, "-c", script]
        ready = str(receiver_config / "ready")
        receiver = subprocess.Popen([*command, str(receiver_config), "receive", ready], stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True)
        self.stack.callback(self.stop_process, receiver)
        self.until(lambda: Path(ready).exists() or receiver.poll() is not None)
        if receiver.poll() is not None:
            self.fail(receiver.communicate()[0])
        result = subprocess.run([*command, str(sender_config), "send", ready], timeout=10,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        receiver_output, _ = receiver.communicate(timeout=8)
        self.assertEqual(receiver.returncode, 0, receiver_output)
        self.assertGreater(len(tx.device.transmitted), 1)
        self.assertFalse(rx.device.attempts)
