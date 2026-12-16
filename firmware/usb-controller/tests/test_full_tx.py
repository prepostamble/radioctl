"""Drive the actual UK TX implementation through synthetic USB and SPI pins."""
import os
from pathlib import Path
import random
import unittest

from descriptor import UK_TX_PHY, UK_TX_POLICY
from radioctl import Packet, Session, State
from radioctl.abi import EventCode, Frame, Kind, Op, Outcome, Reply
from radioctl.capabilities import ConfigurationError
from radioctl.session import Rejected
from simulator import FirmwareTransport


@unittest.skipUnless(os.environ.get("RADIOCTL_UK_DEVICE"), "make test")
class FullTX(unittest.TestCase):
    def setUp(self):
        self.link = FirmwareTransport(Path(os.environ["RADIOCTL_UK_DEVICE"]).with_name("controller-spi"))
        self.addCleanup(self.link.close)
        self.session = Session(self.link)
        self.radio, = self.session.negotiate()
        self.radio.configure(UK_TX_PHY)
        self.rx = self.radio.receive()

    def open_gate(self):
        self.radio.tx_policy(arm=True)
        self.link.exchange(f":skip:{UK_TX_POLICY.quarantine_ms}")

    def test_all_lengths_to_spi(self):
        self.open_gate()
        self.assertEqual(self.session.firmware_version, (2, 6))
        caps = self.radio.capabilities
        self.assertEqual((caps.max_rx, caps.max_tx, caps.max_request), (255, 255, 255))
        rng = random.Random(255)
        for length in range(1, 256):
            with self.subTest(length=length):
                data = rng.randbytes(length)
                policy = self.radio.tx_policy(length)
                symbols = (8*length + 16 + 27)//28
                us = 12544 + 1024*(8 + 5*symbols)
                self.assertEqual(policy.estimated_ms, (us + 4000 + 9999)//10000 * 10)
                self.assertEqual(policy.reservation_ms, 650)
                token = self.radio.transmit(data)
                self.assertEqual(self.session.wait_completion(0, token).outcome, Outcome.SENT)
                self.assertEqual(self.link.exchange(":write-buffer"), f":{length} 0e00{data.hex()}")
                self.assertEqual(self.radio.status().state, State.RX)
        # The pin fixture holds TxDone for 401 ms on every attempt.
        self.assertEqual(self.radio.tx_policy().used_ms, 255 * 510)
        self.radio.cancel(self.rx)
        self.assertEqual(self.session.wait_completion(0, self.rx).outcome, Outcome.CANCELLED)

    def test_budget_exhaustion_prevents_spi_launch(self):
        self.open_gate()
        payload = bytes(i ^ 0x55 for i in range(255))
        # 705 completions at 510 ms leave 450 ms, below the 650 ms reserve.
        for _ in range(705):
            token = self.radio.transmit(payload)
            self.assertEqual(self.session.wait_completion(0, token).outcome, Outcome.SENT)
        status = self.radio.tx_policy(255)
        self.assertEqual((status.used_ms, status.remaining_ms), (359550, 450))
        self.assertGreater(status.retry_ms, 0)
        with self.assertRaises(Rejected) as error:
            self.radio.transmit(payload)
        self.assertEqual(error.exception.status, Reply.WAIT)
        self.assertEqual(self.link.exchange(":write-buffer"), ":705 0e00" + payload.hex())
        self.link.exchange(":usb-cycle")
        radio, = Session(self.link).negotiate()
        self.assertEqual(radio.tx_policy().used_ms, status.used_ms)

    def test_full_request_split_across_cdc_packets_with_rx_in_between(self):
        self.open_gate()
        payload = bytes(range(255))
        request = Frame(Kind.REQUEST, 220, Op.TX, 0, payload)
        line = "@" + request.encode().hex()
        self.assertEqual(len(line), 519)
        # Includes splits between the two hex digits of a byte.
        for at in range(0, 512, 64):
            self.link.exchange(":fragment:" + line[at:at+64])
            self.assertEqual(self.link.exchange(":write-buffer"), ":0")
            if at == 256:
                self.link.exchange(":packet")
                self.session.next_event(0.1)
                packet = self.session.next_event(0.1)
                self.assertIsInstance(packet, Packet)
                self.assertEqual(len(packet.payload), 255)
        # The harness removes only the local control prefix.
        self.link.exchange(":fragment:" + line[512:])
        self.link.exchange(":fragment:\r")
        self.assertEqual(self.link.exchange(":write-buffer"), ":0")
        self.link.exchange(":eol")
        self.assertEqual(self.link.receive(0), Frame(Kind.REPLY, 220, Op.TX, 0, bytes([Reply.OK])))
        event = self.link.receive(0)
        self.assertEqual((event.kind, event.token, event.code, event.body[0]),
                         (Kind.EVENT, 220, EventCode.COMPLETE, Outcome.SENT))
        self.assertEqual(self.link.exchange(":write-buffer"), ":1 0e00" + payload.hex())

    def test_oversize_and_abandoned_requests_never_start(self):
        self.open_gate()
        for length in (0, 256):
            with self.assertRaises(ConfigurationError):
                self.radio.transmit(bytes(length))
        # The serial parser discards frames larger than max_request.
        line = "@" + Frame(Kind.REQUEST, 200, Op.TX, 0, bytes(255)).encode().hex()
        for suffix in ("00", "F", "00" * 20, "zz"):
            self.link.exchange(line + suffix)
            self.assertFalse(self.link.pending)
        self.link.exchange(":fragment:" + line)
        self.link.exchange(":usb-cycle")
        self.link.exchange(":eol")
        self.assertFalse(self.link.pending)
        fresh, = Session(self.link).negotiate()
        self.assertTrue(fresh.tx_policy().armed)
        self.assertEqual(fresh.tx_policy().used_ms, 0)
        self.assertEqual(self.link.exchange(":write-buffer"), ":0")

    def test_full_size_interlocks_failure_charge_and_legacy_abi(self):
        payload = bytes([255]) * 255
        with self.assertRaises(Rejected) as error:
            self.radio.transmit(payload)
        self.assertEqual(error.exception.status, Reply.POLICY)
        self.radio.tx_policy(arm=True)
        with self.assertRaises(Rejected) as error:
            self.radio.transmit(payload)
        self.assertEqual(error.exception.status, Reply.WAIT)
        self.link.exchange(":disable")
        self.link.exchange(f":skip:{UK_TX_POLICY.quarantine_ms}")
        with self.assertRaises(Rejected) as error:
            self.radio.transmit(payload)
        self.assertEqual(error.exception.status, Reply.DISABLED)
        self.assertEqual(self.link.exchange(":write-buffer"), ":0")
        self.link.exchange(":enable")
        self.link.exchange(":usb-cycle")
        session = Session(self.link, max_minor=1)
        radio, = session.negotiate()
        self.assertEqual(session.version, (1, 1))
        self.assertEqual(radio.tx_policy(255).estimated_ms, 410)
        radio.configure(UK_TX_PHY)
        radio.receive()
        self.link.exchange(":tx-fail")
        token = radio.transmit(payload)
        self.assertEqual(session.wait_completion(0, token).outcome, Outcome.FAULT)
        self.assertEqual(self.link.exchange(":write-buffer"), ":1 0e00" + payload.hex())
        self.assertEqual(radio.tx_policy().used_ms, 650)
        self.assertFalse(radio.tx_policy().fault)
        self.assertEqual(radio.status().state, State.RX)
