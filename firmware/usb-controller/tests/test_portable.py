"""Black-box tests. Literal wire layouts are independent of the modem generator."""
import os
from pathlib import Path
import struct
import unittest

from radioctl import Configuration, Op, Outcome, Packet, Session, State
from radioctl.abi import Frame, Kind, Metadata, Reply
from radioctl.conformance import check
from radioctl.session import Rejected
from simulator import FirmwareTransport

BUILD = os.getenv("FRAMEWORK_BUILD")
SMALL = Configuration(2, {1: 6489600000, 20: 4800, 25: 0})
LARGE = Configuration(2, {1: 6489650000, 20: 9600, 25: 1})
FULL = bytes(i % 256 for i in range(300))


class Portable:
    def setUp(self):
        self.link = FirmwareTransport(Path(BUILD) / "native" / ("portable-" + self.port))
        self.addCleanup(self.link.close)
        self.step = self.link.exchange
        self.open()

    def open(self):
        self.session = Session(self.link)
        self.a, self.b = self.session.negotiate()
        self.a.configure(LARGE)
        self.b.configure(SMALL)

    def raw(self, code, body, expected, token=247, scope=0):
        self.link.send(Frame(Kind.REQUEST, token, code, scope, body))
        self.assertEqual(self.link.receive(0), Frame(Kind.REPLY, token, code, scope, bytes([expected])))

    def complete(self, token, expected, radio=0):
        result = self.session.wait_completion(radio, token)
        self.assertEqual(result.outcome, expected)
        self.assertIsNone(self.session.next_event(.1))

    def test_schema_and_quantization(self):
        for i in range(2):
            check(self.session, exercise_rx=True, radio_index=i)
        for hz, rate, fmt in [(6489600001, 4800, 0), (6489600000, 4800, 1),
                              (6489600000, 9601, 1), (6489600000, 9600, 2)]:
            self.raw(Op.CONFIGURE, struct.pack("<BQII", 2, hz, rate, fmt), Reply.INVALID)
        self.assertEqual(self.a.read_configuration().configuration, LARGE)
        self.assertEqual(self.a.read_configuration(True).configuration, LARGE)
        self.raw(Op.TX, bytes(17), Reply.POLICY, scope=1)
        self.raw(Op.ACQUIRE, b"", Reply.UNSUPPORTED)
        self.raw(Op.RSSI, b"", Reply.UNSUPPORTED)
        self.raw(Op.STATUS, b"", Reply.INVALID, scope=2)
        self.assertEqual(self.step(":counts"), ":0 0 0 0 0")

    def test_concurrent_rx_partial_nibbles_and_queue_overflow(self):
        x, y = self.a.receive(), self.b.receive()
        self.assertEqual(self.a.read_configuration(True).configuration, LARGE)
        self.assertEqual(self.b.read_configuration(True).configuration, SMALL)
        self.step(":quota:1")
        self.step(":packet:0:300:0")
        self.step(":packet:0:1:99")
        self.step(":packet:0:3:100")
        self.step(":packet:1:17:0")
        self.step(":packet:1:16:0")
        self.assertFalse(self.link.pending)
        self.step(":drain")
        for radio, token, data in [(0, x, FULL), (1, y, FULL[:16]), (0, x, b"c")]:
            event = self.session.next_event(.1)
            self.assertIsInstance(event, Packet)
            self.assertEqual((event.radio, event.token, event.payload), (radio, token, data))
            self.assertEqual(set(event.metadata), {Metadata.CONFIG_ID})
        for radio in (self.a, self.b):
            self.assertEqual(radio.status().metadata[Metadata.DROPPED_PACKETS], 1)
        self.a.cancel(x)
        self.complete(x, Outcome.CANCELLED)
        self.assertEqual(self.b.status().state, State.RX)

    def test_incomplete_packet_abandoned_and_session_reopened(self):
        for quota in (0, 1, 2, 3, 17, 50):
            self.a.receive()
            self.step(f":quota:{quota}")
            self.step(":packet:0:300:0")
            self.step(":packet:0:2:1")
            self.step(":disconnect")
            self.step(":drain")
            self.assertFalse(self.link.pending)
            self.raw(Op.STATUS, b"", Reply.UNSUPPORTED)
            self.open()
            self.assertEqual(self.a.status().state, State.IDLE)

    def test_deferred_payload_survives_commands_and_other_radio(self):
        x = self.a.transmit(FULL)
        self.assertEqual(self.a.status().state, State.TRANSMITTING)
        self.raw(Op.CONFIGURE, b"", Reply.BUSY)
        self.raw(Op.RX, b"", Reply.BUSY, x, 1)
        self.raw(Op.TX, b"X", Reply.POLICY, scope=1)
        self.raw(Op.CANCEL, bytes([x]), Reply.INVALID, scope=1)
        y = self.b.receive()
        self.step(":advance:9999")
        self.step(":packet:1:12:0")
        self.assertEqual(self.session.next_event(.1).token, y)
        self.assertEqual(self.step(":payload:0"), ":" + FULL.hex())
        self.step(":done:0")
        self.complete(x, Outcome.SENT)
        self.step(":done:0")
        self.assertEqual(self.step(":counts"), ":1 0 1 1 0")
        self.b.cancel(y)
        self.complete(y, Outcome.CANCELLED, 1)

    def test_timeout_wrap_disable_stale_irq_and_cancel(self):
        self.step(":advance:4294967290")
        token = self.a.transmit(b"x")
        self.step(":quota:0")
        self.step(":advance:10000")
        self.assertEqual(self.step(":counts"), ":1 0 1 0 0")
        self.step(":drain")
        self.complete(token, Outcome.RADIO_TIMEOUT)
        token = self.a.transmit(b"x")
        self.a.cancel(token)
        self.complete(token, Outcome.CANCELLED)
        self.step(":done:0")
        self.session.token = token - 1
        self.assertEqual(self.a.transmit(b"y"), token)
        self.assertIsNone(self.session.next_event(.1))
        self.step(":enable:0:0")
        self.complete(token, Outcome.DISABLED)
        self.assertEqual(self.step(":counts"), ":3 0 3 0 0")

    def test_fault_during_activation_and_recovery(self):
        self.step(":fault:0:1")
        self.complete(self.a.transmit(b"x"), Outcome.FAULT)
        self.assertEqual(self.a.status().state, State.FAULT)
        self.assertIsNone(self.a.read_configuration(True))
        self.assertEqual(self.step(":counts"), ":1 0 1 0 0")
        self.step(":fault:0:0")
        self.assertEqual(self.a.status().state, State.IDLE)
        self.assertEqual(self.a.read_configuration().configuration, LARGE)
        self.assertIsNone(self.a.read_configuration(True))

    def test_power_loss_and_shared_budget(self):
        self.a.transmit(b"x")
        self.step(":reboot")
        self.open()
        self.assertEqual(self.step(":counts"), ":1 0 0 0 0")
        for _ in range(3):
            self.b.transmit(b"x")
            self.step(":disconnect")
            self.open()
        self.assertEqual(self.step(":counts"), ":4 0 3 0 0")
        self.step(":advance:69999")
        with self.assertRaises(Rejected):
            self.a.transmit(b"x")
        self.step(":advance:1")
        token = self.a.transmit(b"x")
        self.step(":done:0")
        self.complete(token, Outcome.SENT)
        self.assertEqual(self.step(":counts"), ":1 0 4 1 0")

    def test_bad_clock_and_ledger_rejected_before_launch(self):
        self.step(":clock:10")
        self.a.transmit(b"x")
        self.step(":disconnect")
        self.open()
        self.step(":clock:9")
        self.raw(Op.TX, b"x", Reply.POLICY)
        self.step(":clock:11")
        self.raw(Op.TX, b"x", Reply.POLICY)
        self.step(":reboot")
        self.open()
        self.step(":fail-store")
        self.raw(Op.TX, b"x", Reply.POLICY)
        self.step(":storage-ok")
        self.step(":corrupt")
        self.step(":reboot")
        self.open()
        self.raw(Op.TX, b"x", Reply.POLICY)
        self.assertEqual(self.step(":counts"), ":1 0 1 0 0")

    def test_clock_loss_during_deferred_transmit(self):
        token = self.a.transmit(b"x")
        self.step(":invalid")
        self.complete(token, Outcome.FAULT)
        self.raw(Op.TX, b"x", Reply.POLICY)
        self.assertEqual(self.step(":counts"), ":1 0 1 0 0")

    def test_short_write_including_crlf(self):
        # After a short write the next command cannot displace this response.
        for n in range(1, 14):
            self.step(f":quota:{n}")
            self.assertEqual(self.a.status().state, State.IDLE)
        self.step(":drain")
        self.assertEqual(self.b.status().state, State.IDLE)

    def test_unavailable_controller_time(self):
        self.step(":invalid")
        self.raw(Op.TX, b"x", Reply.POLICY)
        self.assertEqual(self.step(":counts"), ":0 0 0 0 0")


@unittest.skipUnless(BUILD, "make test")
class Polling(Portable, unittest.TestCase):
    port = "native"


@unittest.skipUnless(BUILD, "make test")
class Capture(Portable, unittest.TestCase):
    port = "capture"


@unittest.skipUnless(BUILD, "make test")
class Single(unittest.TestCase):
    def test_single_instance_deferred_and_terminal_race(self):
        link = FirmwareTransport(Path(BUILD) / "native/portable-single")
        self.addCleanup(link.close)
        session = Session(link)
        a, = session.negotiate()
        a.configure(LARGE)
        token = a.transmit(FULL)
        link.exchange(":quota:0")
        link.exchange(":done:0")
        # Hardware already settled. Completion is waiting on a blocked wire.
        link.exchange(":drain")
        with self.assertRaises(Rejected):
            a.cancel(token)
        self.assertEqual(session.wait_completion(0, token).outcome, Outcome.SENT)
        self.assertIsNone(session.next_event(.1))
        self.assertEqual(link.exchange(":counts"), ":1 0 1 1 0")
        token = a.transmit(b"x")
        a.cancel(token)
        self.assertEqual(session.wait_completion(0, token).outcome, Outcome.CANCELLED)

    def test_disconnect_in_middle_of_tx_reply(self):
        link = FirmwareTransport(Path(BUILD) / "native/portable-single")
        self.addCleanup(link.close)
        session = Session(link)
        a, = session.negotiate()
        a.configure(LARGE)
        link.exchange(":quota:0")
        link.send(Frame(Kind.REQUEST, 230, Op.TX, 0, FULL))
        self.assertIsNone(link.receive(0))
        link.exchange(":quota:1")
        self.assertEqual(link.exchange(":counts"), ":1 1 0 0 1")
        link.exchange(":disconnect")
        link.exchange(":drain")
        self.assertEqual(link.exchange(":counts"), ":1 0 1 0 0")
        a, = Session(link).negotiate()
        self.assertEqual(a.status().state, State.IDLE)
