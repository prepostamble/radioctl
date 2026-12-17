import ctypes as c
from collections import deque
from contextlib import nullcontext, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import random
import unittest
from unittest.mock import patch

from radioctl.apps.cli import main
from descriptor import CONTROLLER_IDENTITY, TX_PHY, UK_TX_PHY, UK_TX_POLICY, descriptor
from radioctl.abi import Frame, Kind, Op, Outcome, Reply, tlv
from radioctl.capabilities import Configuration, ProtocolError, read_descriptor
from radioctl.session import Rejected, Session
from radioctl.profiles import Profile, validate_profile
from simulator import ACQUIRE, FirmwareTransport


BITS = ((c.c_uint32,), None)
BOOT = UK_TX_POLICY.quarantine_ms
BUCKET_MS = (BOOT - 1000) // 12
MAX_AIRTIME = UK_TX_POLICY.limit_ms


@unittest.skipUnless(os.environ.get("CONTROLLER_TX_LEDGER"), "Run make test")
class LedgerTest(unittest.TestCase):
    def setUp(self):
        lib = self.lib = c.CDLL(os.environ["CONTROLLER_TX_LEDGER"])
        prototypes = {
            "init": BITS, "arm": ((), None), "flags": ((), c.c_uint8),
            "wait": ((c.c_uint32,), c.c_uint32), "used": ((), c.c_uint16),
            "estimate": ((c.c_uint8,), c.c_uint8), "admit": ((c.c_uint32,), c.c_uint32),
            "pending": ((), c.c_bool), "finish": ((c.c_uint32, c.c_uint8, c.c_bool), None),
        }
        for name, (arguments, result) in prototypes.items():
            fn = getattr(lib, "tx_policy_" + name)
            fn.argtypes, fn.restype = arguments, result
            setattr(self, name, fn)
        self.observed = c.c_uint16.in_dll(lib, "tx_rf_ms")

    def reserve(self, now):
        return self.admit(now) == 0

    def commit(self, now, *, observed=0, sent=False, size=32):
        assert self.reserve(now)
        self.observed.value = observed
        self.finish(now, size, sent)

    def test_all_fixed_phy_lengths_and_known_vectors(self):
        # Independent Semtech form in integer microseconds, with documented RF margin.
        for length in range(1, 256):
            groups = (8*length - 4*7 + 28 + 16 + 27)//28
            toa = 12544 + (8 + 5*groups)*1024
            self.assertEqual(self.estimate(length), (toa + 4000 + 9999)//10000)
        self.assertEqual([self.estimate(n) for n in (0, 1, 8, 32, 255)], [0, 3, 5, 8, 41])

    def test_exhaustion_boot_and_last_in_bucket_window(self):
        start = (1 << 32) - 101
        self.lib.tx_policy_init(start)
        self.arm()
        self.assertFalse(self.reserve(start + BOOT - 1))
        t = start + BOOT
        self.commit(t)
        # 552 uncertain attempts plus a 55-unit charge leave exactly
        # one more 65-unit reservation available.
        for i in range(553, 2, -1):
            self.commit(t + BUCKET_MS - 8*i)
        self.commit(t + BUCKET_MS - 16, observed=429, sent=True, size=255)
        self.assertEqual(self.used(), 35935)
        self.commit(t + BUCKET_MS - 8)
        self.assertEqual(self.used(), 36000)
        self.assertFalse(self.reserve(t + 12 * BUCKET_MS))
        self.assertFalse(self.reserve(t + 13 * BUCKET_MS - 1))
        self.assertTrue(self.reserve(t + 13 * BUCKET_MS))
        self.assertEqual(self.used(), 65)
        self.init(t + 13 * BUCKET_MS)
        self.assertFalse(self.flags() & 1)
        self.arm()
        self.assertFalse(self.reserve(t + 13 * BUCKET_MS + BOOT - 1))

    def test_reservation_covers_failures_and_disables_timing_fault(self):
        self.init(0)
        self.arm()
        self.assertTrue(self.reserve(BOOT))
        self.assertTrue(self.pending())
        self.assertEqual(self.used(), 65)
        self.assertFalse(self.reserve(BOOT))
        self.observed.value = 300
        self.finish(BOOT + 300, 1, False)
        self.assertEqual(self.used(), 65)
        self.assertEqual(self.wait(BOOT + 307), 1)
        self.assertFalse(self.reserve(BOOT + 307))
        self.commit(BOOT + 310, observed=510, sent=True)
        self.assertEqual(self.used(), 130)
        self.assertEqual(self.flags() & 4, 4)
        self.arm()
        self.assertFalse(self.reserve(BOOT + 15_000_000))

    def test_long_frame_timing_boundary(self):
        for elapsed, expected, fault in ((0, 41, False), (400, 51, False), (509, 65, False),
                                         (510, 65, True), (65535, 65, True)):
            self.init(0)
            self.arm()
            self.commit(BOOT, observed=elapsed, sent=True, size=255)
            self.assertEqual((self.used(), bool(self.flags() & 4)), (expected, fault))

    def test_random_mixed_traffic_under_fast_clock(self):
        rng = random.Random(903)
        base = (1 << 32) - BOOT - 100
        self.init(base)
        self.arm()
        recent, charged, real = deque(), 0, BOOT
        accepted = rejected = 0
        for _ in range(90000):
            real += rng.randrange(0, 55) if rng.randrange(128) else rng.randrange(40_000, 240_000)
            # Actual real milliseconds versus firmware ticks on the fastest
            # admitted clock. Wrap the latter through zero during the test.
            tick = (base + real * 11//10) & 0xffffffff
            if not self.reserve(tick):
                rejected += 1
                real += self.wait(tick) * 10//11 if rng.randrange(8)==0 else 0
                continue
            accepted += 1
            while recent and recent[0][0] <= real-3600000:
                charged -= recent.popleft()[1]
            self.assertLessEqual(charged + 650, MAX_AIRTIME)
            length = rng.randint(1,255)
            sent = rng.randrange(8) != 0
            tx_end = real + (rng.randint(12,410) if sent else rng.randint(0,450))
            self.observed.value = (tx_end-real)*11//10
            self.finish((base + tx_end*11//10) & 0xffffffff, length, sent)
            retained = (max(self.estimate(length),(self.observed.value+11)//8) if sent else 65)*10
            recent.append((tx_end,retained))
            charged += retained
            self.assertLessEqual(charged, MAX_AIRTIME)
            self.assertLessEqual(self.used()*10, MAX_AIRTIME)
            real = tx_end
        self.assertGreater(real, 24*3600000)
        self.assertGreater(accepted, 3000)
        self.assertGreater(rejected, 1000)


@unittest.skipUnless(os.environ.get("RADIOCTL_UK_DEVICE"), "Run make test")
class FirmwarePolicyTest(unittest.TestCase):
    def setUp(self):
        self.link = FirmwareTransport(os.environ["RADIOCTL_UK_DEVICE"])
        self.addCleanup(self.link.close)
        self.session = Session(self.link)
        (self.radio,) = self.session.negotiate()

    def raw(self, op, payload, radio=0):
        self.link.send(Frame(Kind.REQUEST, 250, op, radio, payload))
        return self.link.receive(0).body[0]

    def configured(self, config=UK_TX_PHY):
        self.radio.configure(config)
        token = self.radio.receive()
        self.assertEqual(self.radio.read_configuration(effective=True).configuration, config)
        return token

    def test_bandwidth_roundtrip_and_full_word_validation(self):
        import struct
        for bw in (62500, 125000, 250000, 500000):
            cfg = Configuration(1, {**UK_TX_PHY.fields, 2: bw})
            self.radio.configure(cfg)
            self.assertEqual(self.radio.read_configuration().configuration, cfg)
        base = struct.pack("<B10I", 1, 869525000, 125000, 7, 5, 18, 8, 250, 2, 22, 10)
        for index in range(9, len(base)):
            if index % 4 == 1 or index in (22, 26):
                continue
            malformed = bytearray(base)
            malformed[index] = 1
            self.assertEqual(self.raw(Op.ACQUIRE, malformed), Reply.INVALID, index)
            if index < 25:
                self.assertEqual(self.raw(Op.CONFIGURE, malformed[:25]), Reply.INVALID, index)
        self.assertEqual(self.radio.read_configuration().configuration, cfg)

    def test_capabilities_and_malformed_arm_cannot_bypass_gate(self):
        self.assertEqual(self.session.version, (1,2))
        self.assertEqual(self.session.identity, CONTROLLER_IDENTITY)
        self.assertEqual(self.radio.capabilities.tx_fixed, UK_TX_PHY)
        self.assertEqual(self.radio.capabilities.tx_airtime, UK_TX_POLICY)
        self.assertEqual(self.radio.capabilities.tx_quiet_ms, 0)
        for body in (b"", b"\x00", b"\x01\x00", b"\x01L", b"\x01LS", b"\x01LR\x00"):
            self.assertEqual(self.raw(Op.TX_POLICY, body), Reply.INVALID)
        self.assertEqual(self.raw(Op.TX_POLICY, b"\x01LR", radio=1), Reply.INVALID)
        self.assertFalse(self.radio.tx_policy().armed)
        self.assertTrue(self.radio.tx_policy().quarantine)
        self.configured()
        self.assertEqual(self.raw(Op.TX,b"x"), Reply.POLICY)
        self.assertTrue(self.radio.tx_policy(arm=True).armed)
        with self.assertRaises(Rejected) as caught:
            self.radio.transmit(b"x")
        self.assertEqual(caught.exception.code, "airtime_deferred")
        self.assertGreater(caught.exception.details["retry_ms"], 1000)
        self.assertEqual(self.raw(Op.TX,b""), Reply.INVALID)
        self.assertEqual(self.raw(Op.TX,bytes(33)), Reply.WAIT)

    def test_defer_remains_nonzero_when_quarantine_expires_during_reply(self):
        self.radio.tx_policy(arm=True)
        self.configured()
        self.link.exchange(":expiry-tick")
        with self.assertRaises(Rejected) as caught:
            self.radio.transmit(b"x")
        self.assertEqual(caught.exception.code, "airtime_deferred")
        self.assertEqual(caught.exception.details["retry_ms"], 1)
        self.assertEqual(self.radio.tx_policy().used_ms, 0)
        token = self.radio.transmit(b"x")
        self.assertEqual(self.session.wait_completion(0, token).outcome, Outcome.SENT)

    def test_policy_keeps_balance_across_reset_usb_and_scan(self):
        self.radio.tx_policy(arm=True)
        self.link.exchange(f":skip:{BOOT}")
        rx = self.configured()
        mark = self.radio.transmit(b"1")
        self.assertEqual(self.session.wait_completion(0,mark).outcome,Outcome.SENT)
        self.link.exchange(":tx-fail")
        self.link.exchange(":skip:8")
        mark = self.radio.transmit(b"2"*32)
        self.assertEqual(self.session.wait_completion(0,mark).outcome,Outcome.FAULT)
        used = self.radio.tx_policy().used_ms
        self.assertEqual(used,740)
        self.radio.cancel(rx)
        self.session.wait_completion(0,rx)
        active = self.radio.acquire(UK_TX_PHY, ACQUIRE)
        self.assertEqual(self.raw(Op.TX,b"x"),Reply.POLICY)
        self.radio.cancel(active)
        self.session.wait_completion(0,active)
        self.link.exchange(":usb-off")
        self.link.exchange(":usb-on")
        self.session = Session(self.link, max_minor=1)
        (self.radio,) = self.session.negotiate()
        self.assertEqual(self.session.version, (1,1))
        self.assertEqual(self.radio.tx_policy().used_ms,used)
        self.assertTrue(self.radio.tx_policy().armed)
        self.link.exchange(":policy-reset")
        self.assertFalse(self.radio.tx_policy().armed)
        self.assertTrue(self.radio.tx_policy().quarantine)
        self.assertEqual(self.radio.tx_policy().remaining_ms,0)

    def test_rejects_frequency_edges_and_changed_modulation(self):
        self.radio.tx_policy(arm=True)
        self.link.exchange(f":skip:{BOOT}")
        for change in ({1:869400000},{1:869650000},{1:TX_PHY.fields[1]}, {1:869524999}, {1:869525001},
                       {2:250000},{3:8},{4:8},{5:0x34},{6:9}):
            conf=Configuration(1,{**UK_TX_PHY.fields,**change})
            rx=self.configured(conf)
            self.assertEqual(self.raw(Op.TX,b"hello"),Reply.POLICY)
            self.radio.cancel(rx)
            self.session.wait_completion(0,rx)
        self.assertEqual(self.radio.tx_policy().used_ms,0)

    def test_profile_examples_and_read_only_inspection(self):
        example = Path(__file__).resolve().parents[1] / "examples/uk-869.json"
        chosen = validate_profile(Profile.load(example), self.radio)
        self.assertEqual(chosen.configuration, UK_TX_PHY)
        output = io.StringIO()
        with patch("radioctl.apps.cli.serial_frames", return_value=nullcontext(self.link)), redirect_stdout(output):
            main(["tx-policy", "--direct", "--length", "8"])
        info = json.loads(output.getvalue())
        self.assertEqual(info["estimated_ms"], 50)
        self.assertFalse(info["armed"])
        self.assertEqual(info["effective_tx"]["fields"]["1"], 869525000)

    def test_cli_gate_requires_explicit_attestation(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            main(["tx-policy", "--direct", "--arm"])
        output=io.StringIO()
        with patch("radioctl.apps.cli.serial_frames",return_value=nullcontext(self.link)), redirect_stdout(output):
            main(["tx-policy", "--direct", "--arm", "--confirm-rf-compliance"])
        self.assertTrue(json.loads(output.getvalue())["armed"])
        self.assertTrue(self.radio.tx_policy().quarantine)


class DescriptorPolicyTest(unittest.TestCase):
    def test_legacy_and_receive_only_descriptors_omit_airtime_policy(self):
        for variant in ("legacy-868","rx-433"):
            raw=descriptor(variant)
            caps=read_descriptor(raw,minor=1)
            self.assertIsNone(caps.tx_airtime)
            self.assertNotIn(Op.TX_POLICY,caps.operations)
            if variant=="rx-433":
                self.assertFalse(caps.max_tx)
        valid = descriptor("uk-869")
        with self.assertRaises(ProtocolError):
            read_descriptor(valid + tlv(22,UK_TX_POLICY.encode()),minor=1)
