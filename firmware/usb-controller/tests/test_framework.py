"""Host against compiled firmware, including deliberately unadvertised requests."""
import os
from pathlib import Path
import struct
import unittest

from descriptor import CONTROLLER_433_DEFAULT, TX_PHY, UK_TX_PHY, descriptor
from radioctl import Session, State, Packet, Outcome
from radioctl.abi import Frame, Incompatible, Kind, Metadata, Op, Reply
from radioctl.capabilities import Configuration
from radioctl.conformance import check
from radioctl.session import Rejected
from simulator import ACQUIRE, FirmwareTransport

BUILD = os.environ.get("FRAMEWORK_BUILD")


class Driver(unittest.TestCase):
    def open(self, name):
        self.link = FirmwareTransport(Path(BUILD) / name)
        self.addCleanup(self.link.close)
        self.session = Session(self.link)
        self.radio, = self.session.negotiate()

    def request(self, code, body=b"", expected=Reply.UNSUPPORTED, token=240):
        self.link.send(Frame(Kind.REQUEST, token, code, 0, body))
        self.assertEqual(self.link.receive(0), Frame(Kind.REPLY, token, code, 0, bytes([expected])))
        self.assertFalse(self.link.pending)


@unittest.skipUnless(BUILD, "make test")
class Native(Driver):
    def test_minimum_minor_and_unsupported_handlers(self):
        for mode, supported in [
            ("tx", {6, 8}), ("wide", {3, 4, 7, 8, 10}), ("sample", {3, 5, 7, 8, 10})
        ]:
            self.open("native/" + mode)
            self.assertEqual(self.session.version, (1, 2))
            self.assertEqual(set(self.radio.capabilities.operations), supported)
            self.assertEqual(self.radio.status().metadata, {})
            check(self.session, exercise_rx=mode == "wide")
            for code in (set(range(3, 13)) | {128, 239}) - supported:
                self.request(code, b"x" if code == Op.TX else b"")
            self.link.exchange(":disconnect")
            self.request(Op.STATUS)
            with self.assertRaises(Incompatible):
                Session(self.link, max_minor=1).negotiate()
            self.assertEqual(Session(self.link).negotiate()[0].status().state, State.IDLE)

    def test_wide_roundtrip_backpressure_and_cancel(self):
        self.open("native/wide")
        self.request(Op.RX, expected=Reply.INVALID)
        cfg = Configuration(32, {1: 7987200000})
        number = self.radio.configure(cfg)
        for value in (b"", b"\x20" + struct.pack("<I", 7987200000 & 0xffffffff),
                      b"\x20" + struct.pack("<Q", 7987200001), b"\x01" + struct.pack("<Q", 7987200000)):
            self.request(Op.CONFIGURE, value, Reply.INVALID)
        self.assertEqual(self.radio.read_configuration().configuration, cfg)
        t = self.radio.receive()
        self.assertEqual(self.radio.read_configuration(True).configuration, cfg)
        self.request(Op.CONFIGURE, b"", Reply.BUSY)
        self.request(Op.CANCEL, b"\x00", Reply.INVALID)
        self.link.exchange(":stall")
        self.link.exchange(":packet")
        self.assertFalse(self.link.pending)
        self.link.exchange(":drain")
        packet = self.session.next_event(0.1)
        self.assertIsInstance(packet, Packet)
        self.assertEqual((packet.token, packet.metadata, packet.payload),
                         (t, {Metadata.CONFIG_ID: number}, bytes(i % 256 for i in range(300))))
        self.radio.cancel(t)
        self.assertEqual(self.session.wait_completion(0, t).outcome, Outcome.CANCELLED)
        self.assertIsNone(self.radio.read_configuration(True))
        self.assertFalse(self.link.pending)

    def test_loss_of_session_releases_payload_and_token(self):
        self.open("native/wide")
        cfg = Configuration(32, {1: 6489600000})
        self.radio.configure(cfg)
        self.radio.receive()
        for step in (":stall", ":packet", ":disconnect", ":drain"):
            self.link.exchange(step)
        self.assertFalse(self.link.pending)
        fresh = Session(self.link)
        radio, = fresh.negotiate()
        self.assertEqual(radio.status().state, State.IDLE)
        self.assertEqual(radio.read_configuration().configuration, cfg)
        t = radio.receive()
        self.link.exchange(":disable")
        self.assertEqual(fresh.wait_completion(0, t).outcome, Outcome.DISABLED)
        self.request(Op.RX, expected=Reply.DISABLED)

    def test_one_shot_has_no_continuous_rx_or_cad(self):
        self.open("native/sample")
        slow, fast = [Configuration(2, {20: rate}) for rate in (4800, 9600)]
        self.radio.configure(slow)
        self.request(Op.ACQUIRE, struct.pack("<BII", 2, 9600, 0), Reply.INVALID)
        self.link.exchange(":advance:4294967294")
        t = self.radio.acquire(fast, {1: 10})
        self.assertEqual(self.radio.read_configuration(True).configuration, fast)
        self.assertEqual(self.radio.read_configuration().configuration, slow)
        self.link.exchange(":advance:9")
        self.assertFalse(self.link.pending)
        self.link.exchange(":advance:1")
        self.assertEqual(self.session.wait_completion(0, t).outcome, Outcome.ACQUISITION_EXPIRED)
        t = self.radio.acquire(fast, {1: 1})
        self.link.exchange(":packet")
        packet = self.session.next_event(0.1)
        self.assertEqual((packet.payload, packet.metadata), (bytes(range(12)), {}))
        self.assertEqual(self.session.wait_completion(0, t).outcome, Outcome.FRAME)
        self.assertFalse(self.link.pending)

    def test_tx_only_without_rx_configuration_or_airtime_query(self):
        self.open("native/tx")
        self.request(Op.TX, b"", Reply.INVALID)
        self.request(Op.TX, bytes(301), Reply.INVALID)
        self.link.exchange(":disable")
        self.request(Op.TX, b"a", Reply.DISABLED)
        self.link.exchange(":enable")
        self.assertEqual(self.link.exchange(":counts"), ":0 0")
        payload = bytes((i % 251) for i in range(300))
        t = self.radio.transmit(payload)
        self.assertEqual(self.session.wait_completion(0, t).outcome, Outcome.SENT)
        self.assertEqual(self.link.exchange(":counts"), f":1 {sum(payload)}")
        self.link.exchange(":fail")
        t = self.radio.transmit(b"x")
        self.assertEqual(self.session.wait_completion(0, t).outcome, Outcome.FAULT)
        self.link.exchange(":block")
        self.request(Op.TX, b"y", Reply.POLICY)
        self.assertEqual(self.link.exchange(":counts"), ":2 120")

    def test_bad_framing_resync(self):
        self.open("native/tx")
        for line in ("@00z0", "@00010600a", "@00010600" + "00" * 302, "@00010600ff\rff"):
            self.link.exchange(line)
            self.assertFalse(self.link.pending)
            self.assertEqual(self.radio.status().state, State.IDLE)
        self.assertEqual(self.link.exchange(":counts"), ":0 0")


@unittest.skipUnless(BUILD, "make test")
class Controller(Driver):
    def test_all_real_descriptors_and_operation_lifetimes(self):
        for name, config in (("legacy-868", TX_PHY), ("rx-433", CONTROLLER_433_DEFAULT),
                             ("uk-869", UK_TX_PHY)):
            with self.subTest(name=name):
                self.open(name + "/controller-sim")
                self.assertEqual(self.session.descriptors[0],
                                 descriptor(name, modern=name == "uk-869"))
                check(self.session, exercise_rx=True)
                self.radio.configure(config)
                t = self.radio.receive()
                self.assertEqual(self.radio.read_configuration(True).configuration, config)
                self.link.exchange(":packet")
                self.session.next_event(0.1)
                self.assertEqual(len(self.session.next_event(0.1).payload), 255)
                self.radio.cancel(t)
                self.assertEqual(self.session.wait_completion(0, t).outcome, Outcome.CANCELLED)
                for step, result in (("quiet", Outcome.QUIET), ("packet", Outcome.FRAME),
                                     ("crc", Outcome.BAD_CRC), ("header-error", Outcome.BAD_HEADER),
                                     ("disable", Outcome.DISABLED)):
                    t = self.radio.acquire(config, ACQUIRE)
                    if step not in ("quiet", "disable"):
                        self.link.exchange(":cad")
                    self.link.exchange(":" + step)
                    self.assertEqual(self.session.wait_completion(0, t).outcome, result)

    def test_legacy_probe_has_original_descriptor_and_policy(self):
        link = FirmwareTransport(Path(BUILD) / "uk-869/controller-sim")
        self.addCleanup(link.close)
        session = Session(link, max_minor=1)
        radio, = session.negotiate()
        self.assertEqual(session.descriptors[0], descriptor("uk-869"))
        check(session, exercise_rx=True)
        self.assertTrue(radio.tx_policy().quarantine)
        self.assertFalse(radio.tx_policy().armed)

    def test_reopen_while_payload_is_still_being_read(self):
        self.open("uk-869/controller-sim")
        self.radio.configure(UK_TX_PHY)
        self.radio.receive()
        self.link.exchange(":disconnect-during-read")
        fresh = Session(self.link)
        radio, = fresh.negotiate()
        radio.configure(UK_TX_PHY)
        radio.receive()
        self.assertFalse(self.link.pending, "packet from old session acquired new token")
        self.assertEqual(radio.status().metadata[Metadata.DROPPED_PACKETS], 1)
        self.link.exchange(":packet")
        fresh.next_event(0.1)
        self.assertIsInstance(fresh.next_event(0.1), Packet)

    def test_rx_only_has_no_tx_path(self):
        self.open("rx-433/controller-sim")
        self.radio.configure(CONTROLLER_433_DEFAULT)
        self.radio.receive()
        self.request(Op.TX_POLICY, b"\x01LR")
        self.request(Op.TX, b"x")
        self.assertEqual(self.radio.status().state, State.RX)

    def test_legacy_guard_and_usb_boundary(self):
        self.open("legacy-868/controller-sim")
        self.radio.configure(TX_PHY)
        token = self.radio.receive()
        self.assertEqual(self.radio.capabilities.max_tx, 32)
        self.request(Op.TX, bytes(33), Reply.INVALID)
        self.request(Op.TX, b"x", Reply.WAIT)
        self.link.exchange(":long")
        self.request(Op.TX, b"x", Reply.BUSY, token)
        t = self.radio.transmit(bytes(32))
        self.assertEqual(self.session.wait_completion(0, t).outcome, Outcome.SENT)
        self.link.exchange(":usb-cycle")
        s = Session(self.link)
        r, = s.negotiate()
        r.configure(TX_PHY)
        r.receive()
        with self.assertRaises(Rejected) as ctx:
            r.transmit(b"x")
        self.assertEqual(ctx.exception.status, Reply.WAIT)
