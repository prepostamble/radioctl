import os
import random
import unittest

from radioctl import Op, Outcome, Packet, Session, State
from radioctl.abi import EventCode, Frame, Kind, Metadata, Reply
from simulator import ACQUIRE, FirmwareTransport
from test_policy import BOOT, UK_TX_PHY


@unittest.skipUnless(os.environ.get("RADIOCTL_UK_DEVICE"), "Run make test")
class RefinementTest(unittest.TestCase):
    def setUp(self):
        self.link = FirmwareTransport(os.environ["RADIOCTL_UK_DEVICE"])
        self.addCleanup(self.link.close)
        self.session = Session(self.link)
        self.radio, = self.session.negotiate()

    def rx(self):
        self.radio.configure(UK_TX_PHY)
        return self.radio.receive()

    def packet(self):
        for _ in range(8):
            event = self.session.next_event(0.1)
            if isinstance(event, Packet):
                return event
        self.fail("Expected a USB packet event")

    def test_incomplete_command_cannot_starve_rx(self):
        self.rx()
        self.link.exchange(":fragment:@003408")
        self.link.exchange(":packet")
        self.assertIn(EventCode.PACKET, [f.code for f in self.link.pending if f.kind == Kind.EVENT])
        self.assertIsInstance(self.packet(), Packet)
        self.assertEqual(self.radio.status().state, State.RX)

    def test_fast_reopen_discards_usb_ownership_not_airtime(self):
        self.radio.tx_policy(arm=True)
        self.link.exchange(f":skip:{BOOT}")
        self.rx()
        sent = self.radio.transmit(b"x")
        self.assertEqual(self.session.wait_completion(0, sent).outcome, Outcome.SENT)
        used = self.radio.tx_policy().used_ms
        self.link.exchange(":backpressure")
        self.link.exchange(":packet")
        self.link.exchange(":usb-cycle")
        self.link.exchange(":drain")
        self.assertFalse(self.link.pending)

        session = Session(self.link)
        radio, = session.negotiate()
        status = radio.status()
        self.assertEqual(status.state, State.IDLE)
        self.assertGreaterEqual(status.metadata[Metadata.DROPPED_PACKETS], 1)
        policy = radio.tx_policy()
        self.assertEqual(policy.used_ms, used)
        self.assertTrue(policy.armed)

    def test_armed_tx_cannot_reuse_active_rx_token(self):
        self.radio.tx_policy(arm=True)
        self.link.exchange(f":skip:{BOOT}")
        rx = self.rx()
        self.link.send(Frame(Kind.REQUEST, rx, Op.TX, 0, b"x"))
        reply = self.link.receive(0)
        self.assertEqual(reply.body[0], Reply.BUSY)
        self.assertEqual(self.radio.tx_policy().used_ms, 0)
        self.radio.cancel(rx)
        self.assertEqual(self.session.wait_completion(0, rx).outcome, Outcome.CANCELLED)

    def test_oversize_and_malformed_flood_during_continuous_rx(self):
        rng = random.Random(552)
        self.rx()
        packets = 0
        for operation in range(600):
            if operation % 12 == 0:
                self.link.exchange(":packet")
                packets += int(isinstance(self.packet(), Packet))
            if operation % 3 == 0:
                # Keep the parser active without committing a request.
                self.link.exchange(":fragment:@" + rng.randbytes(4).hex())
            elif operation % 3 == 1:
                values = bytes((Kind.REQUEST, 100, Op.TX, 0)) + rng.randbytes(256)
                self.link.exchange("@" + values.hex())
            else:
                self.assertEqual(self.radio.status().state, State.RX)
        self.assertEqual(packets, 50)
        self.assertFalse(self.radio.tx_policy().armed)
        self.assertEqual(self.radio.tx_policy().used_ms, 0)

    def test_rx_under_wrapping_timer_and_busy_watchdog_recovery(self):
        rx = self.rx()
        for _ in range(40):
            # Over 11 virtual hours of continuous RX, across multiple u32-us wraps.
            self.link.exchange(":advance:1073741824")
            self.link.exchange(":packet")
            self.assertEqual(len(self.packet().payload), 255)
        self.radio.cancel(rx)
        self.assertEqual(self.session.wait_completion(0, rx).outcome, Outcome.CANCELLED)
        capture = self.radio.acquire(UK_TX_PHY, ACQUIRE)
        self.link.exchange(":fault")
        self.link.exchange(":advance:1600000")
        self.assertEqual(self.session.wait_completion(0, capture).outcome, Outcome.FAULT)
        self.assertGreater(self.radio.status().metadata[Metadata.RECOVERIES], 0)
        self.link.exchange(":unstick")
        self.link.exchange(":advance:1100000")
        self.rx()
        self.assertEqual(self.radio.status().state, State.RX)
