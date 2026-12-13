from contextlib import nullcontext, redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import random
import struct
import unittest
from unittest.mock import patch

from radioctl.apps.cli import check_available, main
from radioctl.sim.abi12_fixtures import Peer12, frequency, packet_format, plan, rule
from radioctl.sim.conformance_fixtures import record, words
from radioctl.sim.virtual import virtual_link
from radioctl import (ConfigurationError, Incompatible, Op, Outcome, ProtocolError,
                      Rejected, Session, State, resolve_configuration, validate_profile, Profile)
from radioctl.abi import Frame, Kind, Reply, tlvs
from radioctl.capabilities import Field, make_descriptor, read_descriptor
from radioctl.configuration import display_value
from radioctl.conformance import check
from radioctl.profiles import export_profile
from radioctl.compile_descriptor import c_header, compile_descriptor


PROFILE = "examples/abi12-uwb-profile.json"


def cli(link, *args, error=None):
    stdout, stderr = StringIO(), StringIO()
    with (patch("radioctl.apps.cli.serial_frames", return_value=nullcontext(link)),
          redirect_stdout(stdout), redirect_stderr(stderr)):
        try:
            main([*args, "--direct", "--json"])
        except SystemExit as status:
            if status.code != 1 or error is None:
                raise AssertionError(stderr.getvalue()) from status
            result = json.loads(stderr.getvalue())
            if result["error"] != error:
                raise AssertionError(result) from status
            return result
    if error:
        raise AssertionError(f"Expected {error}, got {stdout.getvalue()}")
    return json.loads(stdout.getvalue())


def exchange(link, operation, body, radio=0):
    link.send(Frame(Kind.REQUEST, 251, operation, radio, body))
    response = link.receive(0)
    assert (response.kind, response.token, response.code, response.radio) == (Kind.REPLY, 251, operation, radio)
    return response.body[0]


def codes(link):
    return [raw[2] for raw in link.transport.peer.requests]


class Compatibility12Test(unittest.TestCase):
    def test_legacy_contracts_and_new_host_leave_old_requests_unchanged(self):
        for host, model, minor in ((0, "legacy", 0), (1, "legacy", 0), (1, "fsk", 1),
                                    (2, "legacy", 0), (2, "fsk", 1)):
            with self.subTest(host=host, model=model):
                session = Session(virtual_link(model), max_minor=host)
                radio = session.negotiate()[0]
                self.assertEqual(session.version, (1, minor))
                config = resolve_configuration(radio.capabilities, {"bit-rate": "19.2 kbit/s",
                                                                      "frequency": "434.5 MHz",
                                                                      "deviation": "12 kHz"})
                self.assertEqual(len(radio.capabilities.encode_configuration(config)), 13 if minor == 0 else 29)
                radio.configure(config)
                token = radio.receive()
                self.assertEqual(session.next_event(1).token, token)
                radio.cancel(token)
                self.assertEqual(session.wait_completion(0, token).outcome, Outcome.CANCELLED)

    def test_dual_views_and_wire_words_are_checked_independently(self):
        for prior in (0, 1):
            for host in (prior, 2):
                link = virtual_link(f"abi12-dual-v{prior}")
                session = Session(link, max_minor=host)
                radio = session.negotiate()[0]
                negotiated = prior if host == prior else 2
                self.assertEqual(session.version, (1, negotiated))
                reqs = link.transport.peer.requests
                self.assertEqual([raw[4:] for raw in reqs if raw[2] == Op.HELLO],
                                 [b"\x01", b"\x01\x02"] if negotiated == 2 else [b"\x01"])
                self.assertEqual(list(radio.capabilities.families[2]), [1])
                conf = resolve_configuration(radio.capabilities, {"frequency": "868.100 MHz"})
                radio.configure(conf)
                self.assertEqual(reqs[-1][4:], b"\x02" + (868100000).to_bytes(8 if negotiated == 2 else 4, "little"))
                if negotiated:
                    self.assertEqual(radio.read_configuration().configuration, conf)
                token = radio.receive()
                self.assertEqual(session.next_event(1).configuration, conf)
                radio.cancel(token)
                session.wait_completion(0, token)
                if negotiated < 2:
                    with self.assertRaises(ConfigurationError):
                        resolve_configuration(radio.capabilities, {"frequency": "6.4896 GHz"})
                else:
                    self.assertEqual(resolve_configuration(radio.capabilities, {"frequency": "6.4896 GHz"}).fields[1],
                                     6489600000)

    def test_modern_only_rejects_short_hello_and_cannot_downgrade(self):
        for host in (0, 1):
            for model in ("abi12-tx", "abi12-uwb"):
                link = virtual_link(model)
                with self.assertRaisesRegex(Incompatible, "requires ABI 1.2"):
                    Session(link, max_minor=host).negotiate()
                self.assertEqual(codes(link), [Op.HELLO])

    def test_wire_goldens_and_a_dishonest_upgrade(self):
        vectors = json.loads(Path("tests/vectors/radioctl-1.2.json").read_text())
        peer = Peer12("abi12-uwb")
        for request, responses in vectors["exchanges"]:
            self.assertEqual([raw.hex() for raw in peer.receive(bytes.fromhex(request))], responses)
        descriptor = peer.modern_descriptors[0]
        for name in ("wide_frequency", "channel_plan"):
            self.assertIn(bytes.fromhex(vectors[name]), descriptor)
        for name, model in (("condition", "abi12-plans"), ("packet_format", "abi12-formats"),
                            ("confirmation", "abi12-commit-only")):
            self.assertIn(bytes.fromhex(vectors[name]), Peer12(model).modern_descriptors[0])
        link = virtual_link("abi12-dual-v1")
        peer = link.transport.peer
        prior = peer.receive

        def dishonest(raw):
            responses = prior(raw)
            return [responses[0] + b"x"] if raw[2] == Op.HELLO and raw[4:] == b"\x01\x02" else responses

        with patch.object(peer, "receive", dishonest), self.assertRaisesRegex(ProtocolError, "changed across"):
            Session(link).negotiate()


class Capability12Test(unittest.TestCase):
    def test_tx_without_dummy_rx_or_tx_during_configuration(self):
        link = virtual_link("abi12-tx")
        radios = check(link)
        self.assertEqual(radios["wire_abi"], (1, 2))
        with self.assertRaises(ConfigurationError) as missing:
            check(link, exercise_rx=True)
        self.assertEqual(missing.exception.code, "unsupported_operation")
        data = cli(link, "config", "set", "frequency=433.920 MHz")
        self.assertEqual(data["confirmation"], "effective")
        self.assertEqual(data["verified"]["parameters"]["frequency"], 433920000)
        self.assertFalse({Op.RX, Op.ACQUIRE, Op.TX, Op.CANCEL} & set(codes(link)))
        receive = cli(link, "rx", error="unsupported_operation")
        self.assertIn("transmission only", receive["message"])
        self.assertEqual(cli(link, "tx", "test")["outcome"], Outcome.SENT)
        self.assertEqual(link.transport.peer.transmitted, [(0, b"test")])

    def test_immutable_and_heterogeneous_radio_state(self):
        link = virtual_link("abi12-mixed")
        session = Session(link)
        rx, tx = session.negotiate()
        self.assertNotIn(Op.CONFIGURE, rx.capabilities.operations)
        self.assertEqual(rx.configuration.fields[1], 433920000)
        self.assertEqual(rx.apply_configuration(rx.configuration).identifier, 0)
        tx.configure(resolve_configuration(tx.capabilities, {}))
        token = rx.receive()
        self.assertEqual(session.next_event(1).payload, b"fixture packet")
        self.assertIn(Op.TX, tx.status().unavailable_operations)
        with self.assertRaises(ConfigurationError) as unavailable:
            check_available(tx, Op.TX)
        self.assertEqual(unavailable.exception.code, "unavailable_operation")
        with self.assertRaises(Rejected) as conflict:
            tx.transmit(b"test")
        self.assertEqual(conflict.exception.status, Reply.CONFLICT)
        rx.cancel(token)
        session.wait_completion(rx.index, token)
        self.assertEqual(tx.status().state, State.IDLE)
        self.assertFalse(link.transport.peer.transmitted)
        self.assertEqual(cli(virtual_link("abi12-fixed"), "config", "get", "frequency")["value"], 433920000)
        self.assertEqual(check(virtual_link("abi12-fixed"), exercise_rx=True)["radios"][0]["final_state"], "IDLE")

    def test_exact_u64_config_readback_profiles_and_dry_run(self):
        link = virtual_link("abi12-uwb")
        part = cli(link, "config", "explain")
        field = next(row for row in part["modulations"]["family-32"] if row["name"] == "frequency")
        self.assertEqual((field["wire_bits"], field["values"]), (64, [6489600000, 7987200000]))
        self.assertEqual(part["channel_plans"][0]["channels_hz"]["9"], 7987200000)
        for command in (("validate",), ("diff",), ("apply", "--dry-run")):
            result = cli(link, "config", *command, "--profile", PROFILE)
            self.assertEqual(result["requested"]["parameters"]["frequency"], 7987200000)
            self.assertEqual(result["validation_scope"], "descriptor")
        self.assertFalse({Op.CONFIGURE, Op.TX, Op.RX} & set(codes(link)))
        self.assertEqual(cli(link, "config", "apply", "--profile", PROFILE)["confirmation"], "effective")
        self.assertEqual(cli(link, "config", "diff", "--profile", PROFILE)["changes"], {})
        self.assertEqual(cli(link, "config", "get", "frequency")["value"], 7987200000)
        exported = Profile.parse(cli(link, "config", "export"))
        radio = Session(virtual_link("abi12-uwb")).negotiate()[0]
        self.assertEqual(validate_profile(exported, radio).configuration.fields[1], 7987200000)
        with self.assertRaises(ConfigurationError) as wrong:
            resolve_configuration(radio.capabilities, {"channel": 5, "frequency": "7.9872 GHz"})
        self.assertEqual((wrong.exception.code, wrong.exception.details["permitted"]), ("channel", (6489600000,)))
        peer = link.transport.peer
        receive = peer.receive

        def truncated(raw):
            response = receive(raw)
            return [response[0][:-1]] if raw[2] == Op.READ_CONFIG else response

        session = Session(link)
        (radio,) = session.negotiate()
        with patch.object(peer, "receive", truncated), self.assertRaisesRegex(ProtocolError, "configuration length"):
            radio.read_configuration(effective=True)
        self.assertTrue(session.failed)

    def test_u64_maximum_and_checked_legacy_quantities(self):
        maximum = (1 << 64) - 1
        schema = {2: (Field(1, (1, maximum), True, width=8),)}
        data = make_descriptor("Numerical boundary", 0, 127, schema, {Op.CONFIGURE: (), Op.TX: (), Op.STATUS: ()}, minor=2)
        caps = read_descriptor(data, minor=2)
        cfg = resolve_configuration(caps, {"frequency": f"{maximum} Hz"})
        self.assertEqual(caps.encode_configuration(cfg), b"\x02" + b"\xff" * 8)
        self.assertEqual(caps.decode_configuration(b"\x02" + b"\xff" * 8), cfg)
        self.assertEqual(export_profile(caps, cfg)["parameters"]["frequency"], f"{maximum} Hz")
        for requested, reason in ((f"{maximum + 1} Hz", "numeric_overflow"), ("7.9872000001 GHz", "unsupported_precision")):
            with self.assertRaises(ConfigurationError) as bad:
                resolve_configuration(caps, {"frequency": requested})
            self.assertEqual(bad.exception.code, reason)
        for requested, expected in (("433.920 MHz", 433920000), ("868.100 MHz", 868100000),
                                    ("2.405 GHz", 2405000000), ("6.4896 GHz", 6489600000)):
            self.assertEqual(resolve_configuration(caps, {"frequency": requested}).fields[1], expected)
        self.assertEqual(display_value(6489600000, "Hz"), "6.4896 GHz")
        step = Field(1, (6489600000, 6490000000), True, step=12500, width=8)
        ops = {Op.CONFIGURE: (), Op.TX: (), Op.STATUS: ()}
        caps = read_descriptor(make_descriptor("Stepped frequency", 0, 127, {2: (step,)}, ops, minor=2), minor=2)
        self.assertEqual(resolve_configuration(caps, {"frequency": "6.4896125 GHz"}).fields[1], 6489612500)
        with self.assertRaises(ConfigurationError) as off_step:
            resolve_configuration(caps, {"frequency": "6.489612501 GHz"})
        self.assertEqual(off_step.exception.code, "out_of_range")

    def test_channel_plan_and_overlapping_conditional_policy(self):
        link = virtual_link("abi12-plans")
        session = Session(link)
        radio = session.negotiate()[0]
        self.assertNotIn(1, radio.capabilities.families[1])
        self.assertEqual(radio.capabilities.physical_families[1][23].limits, (0, 15))
        bad = cli(link, "config", "set", "channel=6", "--dry-run", error="channel")
        self.assertEqual((bad["details"]["plan"], bad["details"]["permitted"]),
                         ("manufacturer_plan_a", [1, 3, 5, 7]))
        wrong = resolve_configuration(radio.capabilities, {"channel": 7, "bandwidth": "250 kHz"})
        radio.configure(wrong)
        with self.assertRaises(ConfigurationError) as power:
            radio.transmit(b"payload")
        self.assertEqual(power.exception.details["parameter"], "tx-power")
        self.assertEqual(power.exception.details["when"], {"channel": 7})
        self.assertNotIn(Op.TX, codes(link))
        self.assertEqual(exchange(link, Op.TX, b"payload"), Reply.POLICY)
        restricted = resolve_configuration(radio.capabilities,
                                           {"channel": 7, "bandwidth": "250 kHz", "tx-power": "-3 dBm"})
        radio.configure(restricted)
        with self.assertRaises(ConfigurationError) as overlap:
            radio.transmit(b"payload")
        self.assertEqual(overlap.exception.details["when"], {"bandwidth": 250000})
        profile = Profile.parse({"schema": 1, "name": "Wide TX", "modulation": "lora",
                                 "parameters": {"channel": 7, "bandwidth": "250 kHz", "tx-power": "-3 dBm"},
                                 "requires": {"operations": ["tx"]}})
        with self.assertRaises(ConfigurationError):
            validate_profile(profile, radio)
        allowed = resolve_configuration(radio.capabilities,
                                        {"channel": 7, "bandwidth": "250 kHz", "tx-power": "-10 dBm"})
        radio.configure(allowed)
        tx = radio.transmit(b"payload")
        self.assertEqual(session.wait_completion(0, tx).outcome, Outcome.SENT)
        modes = {next(iter(row["when"])): row["parameter"] for row in
                 cli(link, "config", "explain")["constraints"] if row["operation"] == "all"}
        with self.assertRaises(ConfigurationError):
            resolve_configuration(radio.capabilities, {key: 1 for key in (*modes, *modes.values())})
        self.assertEqual(exchange(link, Op.CONFIGURE, b"\x01" + words(6, 1, 125000, 0, 0, 0)), Reply.COMBINATION)

    def test_per_format_length_enforced_before_transmit_and_during_receive(self):
        link = virtual_link("abi12-formats")
        session = Session(link)
        radio = session.negotiate()[0]
        self.assertEqual(cli(link, "config", "explain")["packet_formats"][0]["frame_max"], 129)
        radio.configure(resolve_configuration(radio.capabilities, {}))
        with self.assertRaises(ConfigurationError) as failure:
            radio.transmit(bytes(512))
        self.assertEqual((failure.exception.code, failure.exception.details["format"], failure.exception.details["maximum"]),
                         ("packet_length", "short_frame", 127))
        rejected = cli(link, "tx", "41" * 512, "--hex", error="packet_length")
        self.assertEqual(rejected["details"]["requested"], 512)
        self.assertNotIn(Op.TX, codes(link))
        self.assertEqual(exchange(link, Op.TX, bytes(512)), Reply.RANGE)
        for fmt, expected in ((1, 127), (2, 2047)):
            radio.configure(resolve_configuration(radio.capabilities, {"packet-format": fmt}))
            token = radio.receive()
            self.assertEqual(len(session.next_event(2).payload), expected)
            radio.cancel(token)
            session.wait_completion(0, token)
            token = radio.transmit(bytes(expected))
            self.assertEqual(session.wait_completion(0, token).outcome, Outcome.SENT)
        radio.configure(resolve_configuration(radio.capabilities, {"packet-format": 1}))
        token = radio.receive()
        session.next_event(1)
        link.transport.emit([bytes((2, token, 1, 0)) + struct.pack("<HB", 128, 0) + bytes(128)])
        with self.assertRaisesRegex(ProtocolError, "Invalid packet length"):
            session.next_event(1)
        self.assertTrue(session.failed)

    def test_confirmation_levels_never_activate_tx(self):
        for model, code in (("abi12-commit-only", "readback_unsupported"), ("abi12-pending", "unconfirmed")):
            link = virtual_link(model)
            cli(link, "config", "set", "frequency=433.92 MHz", error=code)
            self.assertEqual(Op.CONFIGURE in codes(link), model == "abi12-pending")
            self.assertFalse({Op.RX, Op.ACQUIRE, Op.TX} & set(codes(link)))
            state = cli(link, "config", "show")
            self.assertIsNone(state["effective"])
            self.assertEqual(state["confirmation"], "committed" if model == "abi12-pending" else "unavailable")

    def test_generator_outputs_static_wide_and_policy_constants(self):
        document = json.loads(Path("examples/abi12-channel-descriptor.json").read_text())
        raw, caps = compile_descriptor(document)
        self.assertEqual(caps, read_descriptor(raw, minor=2))
        self.assertEqual(caps.channel_plans[0].channels[1], (9, 7987200000))
        header = c_header(raw, caps, "example")
        self.assertIn("UINT64_C(7987200000)", header)
        self.assertIn("EXAMPLE_FORMAT_32_6_0_MAX 127U", header)
        self.assertIn("static EXAMPLE_ROM uint8_t example", header)


class Descriptor12Test(unittest.TestCase):
    def test_malformed_records_fail_fragmented_discovery(self):
        uwb = Peer12("abi12-uwb").modern_descriptors[0]
        dual = Peer12("abi12-dual-v1").modern_descriptors[0]
        channels = Peer12("abi12-plans").modern_descriptors[0]
        formats = Peer12("abi12-formats").modern_descriptors[0]
        items = lambda raw, code: [value for tag, value in tlvs(raw) if tag == code]
        wide = items(uwb, 17)[0]
        acl = items(channels, 18)[0]
        base = b"".join(record(tag, value) for tag, value in tlvs(channels) if tag != 18)
        mirror = dual.replace(words(868100000), words(868300000), 1)
        failures = (
            ("duplicate wide", uwb + record(17, wide)),
            ("truncated wide", uwb.replace(record(17, wide), record(17, wide[:-1]))),
            ("conflicting mirror", mirror),
            ("unknown predicate", channels.replace(record(18, acl), record(18, acl[:6] + b"\x02" + acl[7:]))),
            ("unknown reference", channels + rule(1, 0, 99, (), (1,))),
            ("self guard", channels + rule(1, 0, 23, ((23, 1),), (1,))),
            ("too deep", channels + record(18, bytes((1, 0, 23, 5, 1, 1)))),
            ("unrecognized restriction", channels + record(18, bytes((1, 0, 23, 0, 8, 1)))),
            ("contradictory triple", base + rule(1, 0, 23, (), (1, 2))
             + rule(1, 0, 23, (), (1, 3)) + rule(1, 0, 23, (), (2, 3))),
            ("duplicate channel", uwb.replace(record(19, items(uwb, 19)[0]),
                 plan(32, 0, "bad", ((5, 6489600000), (5, 6489600000))))),
            ("plan too large", uwb + record(19, struct.pack("<BIB", 32, 0, 1) + b"x\x11")),
            ("frame cap", formats.replace(record(20, items(formats, 20)[0]),
                 packet_format(2, 4, 1, 2048, "too_large"))),
            ("mandatory extension", uwb + record(192, b"new")),
            ("required feature", uwb + record(9, b"\xfe")),
        )
        for name, descriptor in failures:
            with self.subTest(name=name):
                link = virtual_link("abi12-uwb")
                link.transport.chunk_size = 5
                link.transport.peer.modern_descriptors = [descriptor]
                session = Session(link)
                with self.assertRaises(ProtocolError):
                    session.negotiate()
                self.assertTrue(session.failed)
        link = virtual_link("abi12-uwb")
        link.transport.peer.modern_descriptors = [uwb + record(120, b"skip")]
        self.assertEqual(Session(link).negotiate()[0].capabilities.name, "Wide UWB")

    def test_partition_limit_and_seeded_decoder_mutations(self):
        fields = tuple(Field(key, (0, 1), default=0) for key in range(40, 50))
        base = make_descriptor("Partition test", 0, 16, {2: fields},
                               {Op.CONFIGURE: (), Op.STATUS: (), Op.TX: ()}, minor=2)
        rules = b"".join(rule(2, 0, 40, ((key, 1),), (0, 1)) for key in range(41, 50))
        with self.assertRaisesRegex(ProtocolError, "partition"):
            read_descriptor(base + rules, minor=2)
        rng = random.Random(60318)
        corpus = [Peer12(name).modern_descriptors[0] for name in ("abi12-uwb", "abi12-formats", "abi12-plans")]
        for trial in range(600):
            original = corpus[trial % len(corpus)]
            candidate = bytearray(original if trial % 4 else original[:rng.randrange(len(original))])
            if candidate:
                candidate[rng.randrange(len(candidate))] ^= rng.randint(1, 255)
            try:
                read_descriptor(bytes(candidate), minor=2)
            except ProtocolError:
                pass
