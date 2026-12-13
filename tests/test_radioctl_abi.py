import os
from contextlib import contextmanager
import pty
import select
from threading import Event, Thread
import unittest
from unittest.mock import patch

from radioctl.apps.scan import Scanner, Visit
from radioctl.sim.virtual import DESCRIPTOR, FSK, VirtualTransport, VirtualDevice
from radioctl import Configuration, Metadata, Op, Outcome, Packet, ProtocolError, Session, State, discover
from radioctl.abi import Frame, Kind, Reply, tlv
from radioctl.capabilities import read_descriptor
from radioctl.session import Rejected
from radioctl.transport import serial_frames

FSK_CONFIG = Configuration(FSK, {1: 434500000, 20: 38400, 21: 12000})
LORA_CONFIG = Configuration(1, {1: 869618000, 2: 62500, 3: 8, 4: 8, 5: 18, 6: 16})
ACQUIRE = {1: 250, 2: 2, 3: 22, 4: 10}


class AbiTest(unittest.TestCase):
    def test_discovery_uses_the_supplied_transport_and_skips_missing_endpoints(self):
        @contextmanager
        def opener(path):
            if path == "missing":
                raise FileNotFoundError(path)
            yield VirtualTransport()

        missing = []
        (device,) = discover(["missing", "virtual"], opener=opener, on_error=lambda path, _: missing.append(path))
        self.assertEqual(missing, ["missing"])
        self.assertEqual(device.abi, (1, 0))
        self.assertEqual(len(device.radios), 2)

    def test_fragmented_cdc_and_exclusive_serial_ownership(self):
        master, slave = pty.openpty()
        path = os.ttyname(slave)
        stop = Event()
        device = VirtualDevice()

        def worker():
            pending = b""
            while not stop.is_set():
                if not select.select([master], [], [], 0.05)[0]:
                    continue
                pending += os.read(master, 4096)
                while b"\n" in pending:
                    line, pending = pending.split(b"\n", 1)
                    response = b"".join(b"@" + frame.encode().hex().encode() + b"\r\n"
                                        for frame in device.handle(bytes.fromhex(line[1:].decode())))
                    os.write(master, response[:3])
                    os.write(master, response[3:])

        thread = Thread(target=worker)
        thread.start()
        try:
            with patch("radioctl.transport.fcntl.ioctl"), serial_frames(path) as link:
                with self.assertRaises(BlockingIOError), serial_frames(path):
                    self.fail("A second reader acquired the same port")
                session = Session(link)
                radio = session.negotiate()[1]
                radio.configure(FSK_CONFIG)
                token = radio.receive()
                self.assertEqual(session.next_event(timeout=1).token, token)
        finally:
            stop.set()
            thread.join(timeout=1)
            os.close(master)
            os.close(slave)

    def test_virtual_different_phy_two_radios_and_event_before_reply(self):
        link = VirtualTransport()
        device = Session(link)
        first, second = device.negotiate()
        self.assertEqual(device.identity, "Virtual FSK device")
        self.assertEqual(list(first.capabilities.families), [FSK])
        token = second.configure(FSK_CONFIG)
        rx = second.receive()
        packet = device.next_event(1)
        self.assertEqual((packet.radio, packet.token, packet.payload), (1, rx, link.device.next_payload))
        self.assertEqual(packet.metadata[Metadata.FREQUENCY_ERROR_HZ], -47)
        self.assertEqual(packet.metadata[Metadata.CONFIG_ID], token)
        self.assertNotIn(Metadata.RSSI_HALF_DBM, packet.metadata)
        second.cancel(rx)
        self.assertEqual(device.next_event(1).outcome, Outcome.CANCELLED)
        tx = second.transmit(b"\x01\x02")
        self.assertEqual(device.next_event(1).token, tx)
        self.assertEqual(link.device.transmitted, [(1, b"\x01\x02")])

    def test_malformed_descriptors_and_unsupported_operations(self):
        for malformed in (b"", DESCRIPTOR[:-1], DESCRIPTOR + tlv(1, b"x"),
                          DESCRIPTOR + tlv(2, b"\x08\x01\x00\x10")):
            with self.subTest(malformed=malformed[:12]), self.assertRaises(ProtocolError):
                Session(VirtualTransport(VirtualDevice(malformed))).negotiate()
        link = VirtualTransport()
        radio = Session(link).negotiate()[0]
        for config in (LORA_CONFIG, Configuration(FSK, {1: 4, 20: 9600, 21: 3000})):
            with self.assertRaises(ValueError):
                radio.configure(config)
        with self.assertRaises(ValueError):
            radio.diagnostics(Op.RSSI)
        with self.assertRaises(ValueError):
            radio.acquire(FSK_CONFIG, {1: 0})
        with self.assertRaises(ValueError):
            radio.transmit(bytes(129))

    def test_disconnection_during_command_is_terminal_without_retry(self):
        link = VirtualTransport()
        session = Session(link)
        radio = session.negotiate()[0]
        link.connected = False
        with self.assertRaisesRegex(OSError, "disconnected"):
            radio.status()
        with self.assertRaisesRegex(OSError, "reopen"):
            radio.status()
        self.assertTrue(session.failed)

    def test_host_schedule_uses_generic_device_and_reports_only_supported_metrics(self):
        link = VirtualTransport()
        radio = Session(link).negotiate()[0]
        visits = [Visit("a", FSK_CONFIG, {1: 30}), Visit("b", FSK_CONFIG, {1: 20})]
        scan = Scanner(radio, visits)
        events = []
        ticks = iter(range(1000))
        scan.run(0.4, lambda visit, event: events.append((visit.name, event)), clock=lambda: next(ticks) / 100)
        first_pass = [name for name, packet in events if isinstance(packet, Packet)][:2]
        self.assertEqual(first_pass, ["a", "b"])
        self.assertGreater(scan.stats["a"].counts["received"], 0)
        self.assertIsNone(scan.stats["a"].occupied_us)
