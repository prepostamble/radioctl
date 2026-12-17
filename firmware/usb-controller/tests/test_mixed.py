"""Exercise the linked C controller through the unmodified Python ABI."""
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

from radioctl import Configuration, Op, Outcome, Session, State
from radioctl.abi import Frame, Kind, Metadata, Reply
from radioctl.conformance import check
from simulator import FirmwareTransport

BUILD = os.getenv("FRAMEWORK_BUILD")
CHIRP = Configuration(1, {1: 868300000, 2: 125000, 3: 8})
FSK = Configuration(2, {23: 1, 20: 9600, 25: 1})
SHORT = Configuration(2, {23: 0, 20: 19200, 25: 0})


@unittest.skipUnless(BUILD, "make test")
class Mixed(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.native = Path(BUILD) / "native"
        self.link = None
        self.addCleanup(self.close)
        self.boot("factory")

    def close(self):
        if self.link:
            self.link.close()
            self.link = None

    def boot(self, mode="resume", now=1000):
        self.close()
        self.link = FirmwareTransport(self.native / "mixed", self.dir, mode, str(now))
        self.step = self.link.exchange
        self.connect()

    def connect(self):
        self.s = Session(self.link)
        self.a, self.b, self.c, self.d = self.s.negotiate()
        for radio, cfg in zip((self.a, self.b, self.c, self.d), (CHIRP, FSK, SHORT, FSK)):
            radio.configure(cfg)

    def raw(self, scope, op, body, expected, token=230):
        self.link.send(Frame(Kind.REQUEST, token, op, scope, body))
        self.assertEqual(self.link.receive(0), Frame(Kind.REPLY, token, op, scope, bytes([expected])))

    def done(self, index, token, result):
        self.assertEqual(self.s.wait_completion(index, token).outcome, result)

    def test_discovery_and_conformance(self):
        caps = [r.capabilities for r in (self.a, self.b, self.c, self.d)]
        self.assertEqual([(c.max_rx, c.max_tx, c.resource_group) for c in caps],
                         [(96, 96, None), (32, 32, 9), (16, 0, 9), (0, 16, None)])
        self.assertEqual(caps[1].channel_plans[0].channels[1], (1, 434120000))
        self.assertEqual(caps[1].packet_format(SHORT, Op.TX).interface_max, 8)
        self.raw(1, Op.CONFIGURE, struct.pack("<BIII", 2, 2, 9600, 0), Reply.INVALID)
        self.raw(0, Op.CONFIGURE, struct.pack("<BIII", 1, 868100000, 125000, 263), Reply.INVALID)
        self.raw(1, Op.CONFIGURE, caps[0].encode_configuration(CHIRP), Reply.INVALID)
        self.raw(1, Op.TX, bytes(33), Reply.INVALID)
        self.raw(2, Op.TX, b"x", Reply.UNSUPPORTED)
        self.raw(3, Op.RX, b"", Reply.UNSUPPORTED)
        self.raw(4, Op.STATUS, b"", Reply.INVALID)
        for i, (r, cfg) in enumerate(zip((self.a, self.b, self.c, self.d), (CHIRP, FSK, SHORT, FSK))):
            self.assertEqual(r.read_configuration().configuration, cfg)
            check(self.s, exercise_rx=i != 3, radio_index=i)

    def test_antenna_spi_and_tokens(self):
        x, y = self.a.receive(), self.c.receive()
        self.raw(1, Op.TX, b"x", Reply.BUSY)
        self.raw(1, Op.RX, b"", Reply.BUSY)
        self.raw(1, Op.STATUS, b"", Reply.BUSY, x)
        self.raw(1, Op.CANCEL, bytes([x]), Reply.INVALID)
        self.step(":bus:1:1")
        self.step(":packet:0:96:10")
        self.step(":packet:2:9:0")  # format rejects oversized FIFO frame
        self.step(":packet:2:8:20")
        event = self.s.next_event(.1)
        self.assertEqual((event.radio, event.token, event.payload), (2, y, bytes(range(20, 28))))
        self.step(":bus:0:0")
        event = self.s.next_event(.1)
        self.assertEqual((event.radio, event.token, event.payload), (0, x, bytes(range(10, 106))))
        self.c.cancel(y)
        self.done(2, y, Outcome.CANCELLED)
        self.b.configure(SHORT)
        self.raw(1, Op.TX, bytes(9), Reply.POLICY)
        self.done(1, self.b.transmit(bytes(8)), Outcome.SENT)
        self.assertEqual(self.a.status().state, State.RX)
        self.assertEqual(self.step(":counts"), ":7 0")

    def test_mixed_deadlines_backpressure_and_reset(self):
        x, y = self.a.transmit(b"x"), self.d.transmit(b"y")
        self.done(1, self.b.transmit(b"z"), Outcome.SENT)
        self.assertEqual(self.step(":counts"), ":68 2")
        self.step(":quota:0")
        self.step(":advance:80")
        self.assertEqual(self.step(":counts"), ":68 1")
        self.step(":fault:0:1")
        self.assertEqual(self.step(":counts"), ":68 0")
        self.step(":quota:51")
        self.done(3, y, Outcome.RADIO_TIMEOUT)
        self.done(0, x, Outcome.FAULT)
        self.assertEqual(self.a.status().state, State.FAULT)
        self.done(1, self.b.transmit(b"z"), Outcome.SENT)
        self.step(":fault:0:0")
        self.assertEqual(self.a.status().metadata[Metadata.RECOVERIES], 1)
        token = self.a.transmit(b"x")
        self.step(":advance:499")
        self.assertEqual(self.a.status().state, State.TRANSMITTING)
        self.step(":advance:1")
        self.done(0, token, Outcome.RADIO_TIMEOUT)

    def test_cancel_late_irq_reuse_and_session_loss(self):
        token = self.a.transmit(b"a")
        self.a.cancel(token)
        self.done(0, token, Outcome.CANCELLED)
        self.s.token = token - 1
        self.assertEqual(self.a.transmit(b"b"), token)
        self.step(":irq:0:1")
        self.assertEqual(self.a.status().state, State.TRANSMITTING)
        self.step(":irq:0:2")
        self.done(0, token, Outcome.SENT)
        self.d.transmit(b"c")
        self.b.receive()
        self.step(":quota:1")
        self.step(":packet:1:32:1")
        self.step(":disconnect")
        self.step(":quota:51")
        self.raw(2, Op.STATUS, b"", Reply.UNSUPPORTED)
        self.connect()
        self.assertEqual(self.step(":counts"), ":112 0")
        x = self.d.transmit(b"d")
        self.step(":irq:3:1")
        self.step(":enable:3:0")
        self.done(3, x, Outcome.DISABLED)

    def test_rx_reset_isolated_during_partial_output(self):
        x, y = self.a.receive(), self.b.receive()
        self.step(":quota:1")
        self.step(":packet:1:32:0")
        self.step(":fault:1:1")
        self.step(":packet:0:96:0")
        self.step(":quota:51")
        for r, token, n in [(1, y, 32), (0, x, 96)]:
            event = self.s.next_event(.1)
            self.assertEqual((event.radio, event.token, event.payload), (r, token, bytes(range(n))))
        self.done(1, y, Outcome.FAULT)
        self.assertEqual(self.a.status().state, State.RX)
        self.step(":fault:1:0")
        self.assertEqual(self.b.status().state, State.IDLE)

    def test_power_loss_aggregate_debt_and_expiration(self):
        self.a.transmit(bytes(96))
        self.assertEqual(self.step(":counts"), ":298 1")
        self.link.process.stdin.write(":crash\n")
        self.link.process.stdin.flush()
        self.boot()
        for _ in range(3):
            self.done(1, self.b.transmit(bytes(32)), Outcome.SENT)
        self.assertEqual(self.step(":counts"), ":400 0")
        self.boot(now=61499)
        for i in (0, 1, 3):
            self.raw(i, Op.TX, b"x", Reply.POLICY)
        self.step(":advance:1")
        x = self.d.transmit(b"x")
        self.step(":irq:3:1")
        self.done(3, x, Outcome.SENT)
        self.assertEqual(self.step(":counts"), ":8 0")

    def test_stale_missing_corrupt_and_discontinuous(self):
        pages = self.dir / "pages"
        old = pages.read_bytes()
        self.done(1, self.b.transmit(b"x"), Outcome.SENT)
        self.boot(now=999)
        self.raw(0, Op.TX, b"x", Reply.POLICY)
        self.boot()
        self.step(":clock:999")
        self.raw(1, Op.TX, b"x", Reply.POLICY)
        self.close()
        good = pages.read_bytes()
        for data in (good[:-1] + bytes([good[-1] ^ 1]), old, b""):
            pages.write_bytes(data)
            self.boot()
            self.raw(1, Op.TX, b"x", Reply.POLICY)
            self.assertGreater(self.a.receive(), 0)
            self.close()
        pages.write_bytes(good)
        (self.dir / "anchor").unlink()
        self.boot()
        self.raw(1, Op.TX, b"x", Reply.POLICY)

    def test_failed_commit_freezes_domain_only(self):
        self.done(1, self.b.transmit(b"x"), Outcome.SENT)
        token = self.a.transmit(b"x")
        self.assertEqual(self.step(":counts"), ":60 1")
        (self.dir / "anchor").write_bytes(bytes(16))
        self.raw(3, Op.TX, b"x", Reply.POLICY)
        self.done(0, token, Outcome.FAULT)
        self.assertEqual(self.step(":counts"), ":60 0")
        self.raw(1, Op.TX, b"x", Reply.POLICY)
        self.assertGreater(self.c.receive(), 0)
        self.assertEqual(self.c.status().state, State.RX)

    def test_backend_reset_does_not_reassign_irq(self):
        self.step(":bus:0:1")
        self.raw(1, Op.TX, b"x", Reply.POLICY)
        beacon = self.d.transmit(b"ok")
        self.step(":bus:1:0")
        first = self.a.transmit(b"a")
        self.step(":fault:0:1")
        self.done(0, first, Outcome.FAULT)
        self.step(":fault:0:0")
        self.assertEqual(self.a.read_configuration().configuration, CHIRP)
        second = self.a.transmit(b"b")
        self.step(":irq:0:1")
        self.assertEqual(self.a.status().state, State.TRANSMITTING)
        self.step(":irq:3:1")
        self.done(3, beacon, Outcome.SENT)
        self.step(":irq:0:2")
        self.done(0, second, Outcome.SENT)
        self.assertEqual(self.step(":counts"), ":113 0")

    def test_clock_failure_stops_both(self):
        x, y = self.a.transmit(b"x"), self.d.transmit(b"y")
        self.step(":invalid")
        self.done(0, x, Outcome.FAULT)
        self.done(3, y, Outcome.FAULT)
        self.raw(1, Op.TX, b"x", Reply.POLICY)

    def test_static_elimination(self):
        symbols = subprocess.check_output(["nm", self.native / "portable-single"], text=True)
        for symbol in ("instances", "chirp_instance", "journal_open", "select_output", "next_radio"):
            self.assertNotIn(" " + symbol + "\n", symbols)
        symbols = subprocess.check_output(["nm", self.native / "mixed-include/monitor.o"], text=True)
        for symbol in ("budget_charge", "tx_token", "backend_send", "backend_tx_start"):
            self.assertNotIn(" " + symbol + "\n", symbols)
