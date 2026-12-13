from contextlib import nullcontext, redirect_stderr, redirect_stdout
from dataclasses import replace
from fractions import Fraction
import io
import json
from pathlib import Path
from struct import pack
import tempfile
import unittest
from unittest.mock import patch

from radioctl.apps.cli import main
from radioctl.apps.records import wire_event
from radioctl.sim.conformance_fixtures import NAMESPACE, Peer, fixtures, record, words
from radioctl.sim.virtual import FixtureSerial, virtual_link
from radioctl import Metadata, Op, Outcome, Packet, ProtocolError, Session, State
from radioctl.abi import MAX_BODY, EventCode, Frame, Reply
from radioctl.capabilities import ConfigurationError
from radioctl.configuration import resolve_configuration, resolve_fields
from radioctl.profiles import Profile, validate_profile
from radioctl.registry import family_name
from radioctl.session import ExtensionEvent, Rejected
from radioctl.transport import SerialFrames


def key(name):
    return f"x-{NAMESPACE.hex()}.{name}"


def cli(link, *args, error=None):
    out, err = io.StringIO(), io.StringIO()
    with (patch("radioctl.apps.cli.serial_frames", return_value=nullcontext(link)),
          redirect_stdout(out), redirect_stderr(err)):
        try:
            main([*args, "--direct", "--json"])
        except SystemExit as exit_status:
            if error is None or exit_status.code != 1:
                raise AssertionError(err.getvalue()) from exit_status
            result = json.loads(err.getvalue())
            if result["error"] != error:
                raise AssertionError(result) from exit_status
            return result
    if error:
        raise AssertionError(f"Expected {error}, got {out.getvalue()}")
    return json.loads(out.getvalue())


def setup_radio(model, values=None, family=None):
    link = virtual_link(model)
    session = Session(link)
    radio = session.negotiate()[0]
    radio.configure(resolve_configuration(radio.capabilities, values or {}, family))
    return link.transport, session, radio


def vendor_operation(radio, values):
    schema = radio.capabilities.operations[128]
    return radio.operate(128, resolve_fields(schema, values, 1, 128))


class ExoticPHYTest(unittest.TestCase):
    def test_independent_binary_golden_sequence_and_basic_interoperability(self):
        fixture = json.loads((Path(__file__).parent / "vectors/radioctl-exotic-1.1.json").read_text())
        peer = Peer("fixed")
        for request, expected in fixture["exchanges"]:
            responses = peer.receive(bytes.fromhex(request))
            self.assertEqual([response.hex() for response in responses], expected)
            for response in expected:
                raw = bytes.fromhex(response)
                self.assertEqual(Frame.decode(raw).encode(), raw)
        wire, session, radio = setup_radio("fixed")
        wire.chunk_size = 1
        token = radio.receive()
        pkt = session.next_event(1)
        self.assertEqual((pkt.token, pkt.payload), (token, b"fixture packet"))
        self.assertNotIn(Metadata.RSSI_HALF_DBM, pkt.metadata)
        self.assertNotIn(Metadata.SNR_QUARTER_DB, pkt.metadata)
        self.assertNotIn(Op.ACQUIRE, radio.capabilities.operations)
        with self.assertRaises(ConfigurationError):
            radio.transmit(b"sample")
        radio.cancel(token)
        self.assertEqual(session.wait_completion(0, token).outcome, Outcome.CANCELLED)

    def test_every_fixture_through_config_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "profile.json"
            for model, specs in fixtures().items():
                for index, spec in enumerate(specs):
                    with self.subTest(model=model, radio=index):
                        link = virtual_link(model)
                        peer = link.transport.peer
                        selector = ("--radio", str(index))
                        family = family_name(next(iter(spec.families)))
                        path.write_text(json.dumps({"schema": 1, "name": model, "modulation": family, "parameters": {}}))
                        profile = ("--profile", str(path), *selector)
                        if model == "tx-only":
                            for command in (("explain", *selector), ("validate", *profile), ("diff", *profile),
                                            ("apply", *profile, "--dry-run"), ("apply", *profile),
                                            ("export", *selector), ("show", *selector)):
                                cli(link, "config", *command, error="abi_incompatible")
                            self.assertFalse(any(req[2] in (3, 4, 6) for req in peer.requests))
                            continue
                        explanation = cli(link, "config", "explain", *selector)
                        self.assertIn(family, explanation["modulations"])
                        names = {row["name"] for row in explanation["modulations"][family]}
                        self.assertTrue(all(key(p.name) in names for p in spec.families[next(iter(spec.families))]
                                            if p.name))
                        for command in (("validate",), ("diff",), ("apply", "--dry-run")):
                            result = cli(link, "config", *command, *profile)
                            self.assertTrue(result["valid"])
                            self.assertIn("modulation", result["changes"])
                        self.assertFalse(any(req[2] in (3, 4, 6) for req in peer.requests))
                        if model == "no-readback":
                            cli(link, "config", "apply", *profile, error="readback_unsupported")
                            self.assertFalse(any(req[2] in (3, 4, 6) for req in peer.requests))
                            cli(link, "config", "export", *selector, error="configuration_unavailable")
                            state = cli(link, "config", "show", *selector)
                            self.assertFalse(state["readback_available"])
                            self.assertIsNone(state["effective"])
                            continue
                        if model == "commit-only":
                            cli(link, "config", "apply", *profile, error="timeout")
                            state = cli(link, "config", "show", *selector)
                            self.assertIsNone(state["effective"])
                            self.assertIsNotNone(state["committed"])
                        else:
                            result = cli(link, "config", "apply", *profile)
                            self.assertEqual(result["committed"], result["verified"])
                            self.assertEqual(cli(link, "config", "diff", *profile)["changes"], {})
                            self.assertEqual(cli(link, "config", "show", *selector)["effective"], result["verified"])
                        exported = Profile.parse(cli(link, "config", "export", *selector))
                        radio = Session(link).negotiate()[index]
                        self.assertEqual(validate_profile(exported, radio).configuration, radio.read_configuration().configuration)
                        self.assertFalse(peer.transmitted)

    def test_wmbus_line_codes_presets_asymmetric_tx_and_exact_rate_ratio(self):
        _, session, radio = setup_radio("wmbus")
        s_config = radio.configuration
        self.assertEqual(s_config.fields[129], 1)
        settings = {"frequency": "868.95 MHz", key("preset"): 2, key("line-code"): 2, key("chip-rate"): 100000,
                    key("decoded-bit-rate-num"): 200000, key("decoded-bit-rate-den"): 3,
                    key("framing"): 2, key("symbol-rate"): 100000}
        t_config = resolve_configuration(radio.capabilities, settings)
        self.assertEqual(Fraction(t_config.fields[131], t_config.fields[132]), Fraction(200000, 3))
        with self.assertRaises(Rejected) as mixed:
            radio.configure(resolve_configuration(radio.capabilities, {key("preset"): 2}))
        self.assertEqual(mixed.exception.status, Reply.COMBINATION)
        self.assertIsNotNone(radio.configure(t_config))
        receive = radio.receive()
        self.assertIsInstance(session.next_event(1), Packet)
        radio.cancel(receive)
        session.wait_completion(0, receive)
        with self.assertRaises(ConfigurationError) as wrong_tx:
            radio.transmit(b"t")
        self.assertEqual(wrong_tx.exception.code, "firmware_policy")
        radio.configure(s_config)
        token = radio.transmit(b"s")
        self.assertEqual(session.wait_completion(0, token).outcome, Outcome.SENT)

    def test_oqpsk_channel_dsss_stripped_fcs_cca_and_optional_ack(self):
        wire, session, radio = setup_radio("oqpsk", {key("channel"): 26})
        self.assertEqual(radio.configuration.fields[130], 32)
        self.assertNotIn(Op.ACQUIRE, radio.capabilities.operations)
        token = vendor_operation(radio, {})
        cca = session.next_event(1)
        self.assertEqual((cca.token, cca.payload), (token, NAMESPACE + b"\x01\x01"))
        self.assertEqual(session.wait_completion(0, token).outcome, Outcome.QUIET)
        for enabled in (0, 1):
            radio.configure(resolve_configuration(radio.capabilities, {key("auto-ack"): enabled}))
            token = radio.receive()
            packet = session.next_event(1)
            self.assertEqual(packet.payload, bytes.fromhex("41880134127856") + b"test")
            self.assertEqual(packet.metadata[Metadata.CRC_OK], 1)
            self.assertEqual(packet.metadata.get(128), NAMESPACE + b"\x02\x01" if enabled else None)
            radio.cancel(token)
            session.wait_completion(0, token)
        token = radio.transmit(b"123456789")
        self.assertEqual(session.wait_completion(0, token).outcome, Outcome.SENT)
        self.assertEqual(wire.peer.transmitted_frames[-1], b"123456789\x89\x21")
        spec = wire.peer.radios[0]
        original = spec.payloads[0]
        wire.peer.radios = (replace(spec, payloads=(original[:-1] + bytes((original[-1] ^ 1,)),)),)
        token = radio.receive()
        self.assertEqual(session.next_event(1).metadata[Metadata.CRC_OK], 0)
        radio.cancel(token)
        session.wait_completion(0, token)

    def test_sun_fsk_ofdm_interdependence_and_fragmented_long_packets(self):
        wire, session, radio = setup_radio("sun", {key("fec"): 2, key("rsc-interleave"): 1}, "fsk")
        self.assertEqual(radio.read_configuration().configuration.fields[129], 1)
        with self.assertRaises(ConfigurationError):
            resolve_configuration(radio.capabilities, {key("fec"): 1, key("rsc-interleave"): 1}, "fsk")
        with self.assertRaises(ConfigurationError) as mandatory:
            resolve_configuration(radio.capabilities, {}, "family-31")
        self.assertEqual((mandatory.exception.code, mandatory.exception.details["parameter"]),
                         ("missing_parameter", key("mcs")))
        for family in ("fsk", "family-31"):
            settings = {key("mcs"): 5} if family == "family-31" else {key("fec"): 1}
            radio.configure(resolve_configuration(radio.capabilities, settings, family))
            token = radio.receive()
            for length, mode in zip((256, 2046, 2047), (3, 4, 5)):
                packet = session.next_event(1)
                self.assertEqual(packet.payload, bytes(i % 256 for i in range(length)))
                self.assertEqual(packet.metadata[128], NAMESPACE + bytes((3, mode)))
                self.assertEqual(packet.configuration, radio.configuration)
            radio.cancel(token)
            session.wait_completion(0, token)
        payload = bytes(2047)
        sent = radio.transmit(payload)
        self.assertEqual(session.wait_completion(0, sent).outcome, Outcome.SENT)
        self.assertEqual(wire.peer.transmitted, [(0, payload)])
        with self.assertRaises(ConfigurationError):
            radio.transmit(bytes(2048))

    def test_ble_coding_and_bounded_autonomous_operation(self):
        wire, session, radio = setup_radio("ble-coded", {key("channel"): 37, key("coding-s"): 2})
        for factor in (2, 8):
            radio.configure(resolve_configuration(radio.capabilities, {key("coding-s"): factor}))
            token = radio.receive()
            packet = session.next_event(1)
            self.assertEqual(packet.configuration.fields[129], factor)
            self.assertEqual((packet.configuration.fields[130], packet.configuration.fields[131]), (1, 24))
            self.assertEqual(packet.metadata[Metadata.CRC_OK], 1)
            self.assertNotIn(Metadata.RSSI_HALF_DBM, packet.metadata)
            self.assertIsInstance(packet.metadata[128], bytes)
            radio.cancel(token)
            session.wait_completion(0, token)
        operation = vendor_operation(radio, {key("window"): "1.5 ms"})
        wire.emit(wire.peer.advance(1499))
        self.assertIsNone(session.next_event(0.01))
        self.assertEqual(radio.status().state, State.ACQUIRING)
        wire.emit(wire.peer.advance(1))
        self.assertEqual(session.next_event(1).token, operation)
        self.assertEqual(session.wait_completion(0, operation).outcome, Outcome.QUIET)
        self.assertEqual(radio.status().state, State.IDLE)

    def test_zwave_region_combination_enforced_after_static_validation(self):
        _, _, radio = setup_radio("zwave")
        for region, channel, rate, code in ((1, 0, 40000, 2), (1, 1, 9600, 1), (2, 0, 100000, 2)):
            settings = {key("region"): region, key("channel"): channel,
                        "bit-rate": f"{rate / 1000:g} kbit/s", key("line-code"): code}
            radio.configure(resolve_configuration(radio.capabilities, settings))
            settings[key("line-code")] = 3 - code
            with self.assertRaises(Rejected) as bad_combination:
                radio.configure(resolve_configuration(radio.capabilities, settings))
            self.assertEqual(bad_combination.exception.code, "invalid_combination")

    def test_uwb_clock_domains_wrap_scheduled_start_and_opaque_ranging(self):
        wire, session, radio = setup_radio("uwb", {key("channel"): 9, key("center-khz"): 7987200})
        self.assertEqual(radio.read_configuration().configuration.fields[129] * 1000, 7987200000)
        token = radio.receive()
        samples = [session.next_event(1) for _ in range(2)]
        observed = [(p.metadata[1], int.from_bytes(p.metadata[128][17:22], "little"),
                     int.from_bytes(p.metadata[128][23:27], "little")) for p in samples]
        (host_a, counter_a, clock_a), (host_b, counter_b, clock_b) = observed
        self.assertEqual(((host_b - host_a) % (1 << 32), (counter_b - counter_a) % (1 << 40), clock_b - clock_a),
                         (5, 5, 17))
        self.assertEqual(json.loads(wire_event(samples[0]))["metadata"]["128"], samples[0].metadata[128].hex())
        radio.cancel(token)
        session.wait_completion(0, token)
        wire.peer.clock = (1 << 40) - 2
        token = vendor_operation(radio, {key("start-low"): 3})
        wire.emit(wire.peer.advance(4))
        self.assertIsNone(session.next_event(0.01))
        wire.emit(wire.peer.advance(1))
        self.assertIsInstance(session.next_event(1), ExtensionEvent)
        self.assertEqual(session.wait_completion(0, token).outcome, Outcome.QUIET)

    def test_ax25_frame_boundary_and_gse_demultiplexed_payload(self):
        _, session, radio = setup_radio("ax25")
        token = radio.receive()
        packet = session.next_event(1)
        self.assertEqual(packet.payload[14:16], b"\x03\xf0")
        self.assertEqual(packet.payload[16:], b"hello")
        self.assertEqual(packet.metadata[Metadata.CRC_OK], 1)
        self.assertEqual(session.next_event(1).flags, 2)
        radio.cancel(token)
        _, session, radio = setup_radio("dvb-gse", {key("modcod"): 18})
        radio.receive()
        packet = session.next_event(1)
        self.assertEqual(packet.payload, b"demultiplexed GSE PDU")
        self.assertEqual(packet.metadata[128], NAMESPACE + b"\x04\x01\x01")

    def test_fixed_portable_profile_rejects_incompatible_hardware(self):
        link = virtual_link("fixed")
        exported = Profile.parse({"schema": 1, "name": "fixed", "modulation": "fsk",
                                  "parameters": {"frequency": "433.92 MHz"}})
        radio = Session(link).negotiate()[0]
        self.assertEqual(validate_profile(exported, radio).configuration.fields[1], 433920000)
        with self.assertRaises(ConfigurationError) as mismatch:
            validate_profile(exported, Session(virtual_link("gapped")).negotiate()[0])
        self.assertEqual(mismatch.exception.details["requested"], 433920000)
        for quantity, reason in (("6.4896 GHz", "numeric_overflow"), ("433.9200005 MHz", "unsupported_precision")):
            with self.assertRaises(ConfigurationError) as bad:
                resolve_configuration(radio.capabilities, {"frequency": quantity})
            self.assertEqual(bad.exception.code, reason)
        zero_tuning = Session(virtual_link("oqpsk")).negotiate()[0].capabilities.families[30]
        self.assertNotIn(1, zero_tuning)
        radio = Session(virtual_link("gapped")).negotiate()[0]
        for frequency, code in (("4294967295 Hz", "out_of_range"), ("4294967296 Hz", "numeric_overflow")):
            with self.assertRaises(ConfigurationError) as boundary:
                resolve_configuration(radio.capabilities, {"frequency": frequency})
            self.assertEqual(boundary.exception.code, code)
        caps = Session(virtual_link("lora")).negotiate()[0].capabilities
        self.assertEqual(resolve_configuration(caps, {"bandwidth": "62.5 kHz"}).fields[2], 62500)
        with self.assertRaises(ConfigurationError) as fraction:
            resolve_configuration(caps, {"bandwidth": "62.5005 kHz"})
        self.assertEqual(fraction.exception.code, "unsupported_precision")

        _, _, union = setup_radio("range-union", {"frequency": "410.5 MHz"})
        with self.assertRaises(Rejected) as hole:
            union.configure(resolve_configuration(union.capabilities, {"frequency": "420 MHz"}))
        self.assertEqual(hole.exception.status, Reply.COMBINATION)
        _, _, preset = setup_radio("preset-only", {key("preset"): 9})
        self.assertEqual(preset.read_configuration().configuration.fields[128], 9)
        with self.assertRaises(ConfigurationError):
            resolve_configuration(preset.capabilities, {key("preset"): 4})

    def test_numeric_round_trip_signal_precision_and_runtime_constraints(self):
        wire, session, radio = setup_radio("gapped", {"tx-power": "-3 dBm"})
        token = radio.receive()
        packet = session.next_event(1)
        self.assertEqual(Fraction(packet.metadata[Metadata.RSSI_HALF_DBM], 2), Fraction(-207, 2))
        self.assertEqual(Fraction(packet.metadata[Metadata.SNR_QUARTER_DB], 4), Fraction(-3, 4))
        radio.cancel(token)
        exported = cli(SerialFrames(wire), "config", "export")
        self.assertEqual(exported["parameters"]["tx-power"], -3)
        self.assertEqual(validate_profile(Profile.parse(json.loads(json.dumps(exported))), radio).configuration,
                         radio.configuration)

        wire, session, radio = setup_radio("dynamic")
        with self.assertRaises(ConfigurationError):
            resolve_configuration(radio.capabilities, {"frequency": "433.000001 MHz"})
        settings = resolve_configuration(radio.capabilities, {key("external-clock-trim"): 1})
        with self.assertRaises(Rejected) as state:
            radio.configure(settings)
        self.assertEqual(state.exception.status, Reply.STATE)
        wire.peer.reference_present = True
        radio.configure(settings)
        fractional_step = resolve_configuration(radio.capabilities, {key("offset-half-hz"): 3})
        radio.configure(fractional_step)
        self.assertEqual(Fraction(radio.read_configuration().configuration.fields[129], 2), Fraction(3, 2))
        with self.assertRaises(ConfigurationError):
            resolve_configuration(radio.capabilities, {key("offset-half-hz"): 2})
        token = vendor_operation(radio, {key("duration"): "4294967.295 s"})
        wire.emit(wire.peer.advance(0xfffffffe))
        self.assertIsNone(session.next_event(0.01))
        wire.emit(wire.peer.advance(1))
        self.assertEqual(session.next_event(1).payload[-4:], b"\xff" * 4)
        self.assertEqual(session.wait_completion(0, token).outcome, Outcome.QUIET)
        with self.assertRaises(ConfigurationError) as overflow:
            vendor_operation(radio, {key("duration"): "4294967.296 s"})
        self.assertEqual(overflow.exception.code, "numeric_overflow")

    def test_profile_numeric_parser_rejects_lossy_json_tokens(self):
        wire = virtual_link("fixed")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "profile.json"
            for token in ("433920000.00000000001", "4.3392e8", "NaN", "Infinity"):
                path.write_text('{"schema":1,"name":"numeric","modulation":"fsk","parameters":{"frequency":' + token + '}}')
                error = cli(wire, "config", "validate", "--profile", str(path), error="invalid_profile")
                self.assertEqual(error["details"]["requested"], token)
            for value in (433920000, "433.920000 MHz"):
                path.write_text(json.dumps({"schema": 1, "name": "exact", "modulation": "fsk",
                                            "parameters": {"frequency": value}}))
                self.assertEqual(cli(wire, "config", "validate", "--profile", str(path))
                                 ["requested"]["parameters"]["frequency"], 433920000)

    def test_three_radios_shared_antenna_duplex_and_per_format_limits(self):
        link = virtual_link("shared-antenna")
        session = Session(link)
        radios = session.negotiate()
        config = resolve_configuration(radios[0].capabilities, {})
        for radio in radios:
            radio.configure(config)
        for owner in radios:
            token = owner.receive()
            self.assertEqual(session.next_event(1).radio, owner.index)
            for contender in (radio for radio in radios if radio is not owner):
                self.assertIn(Op.RX, contender.status().unavailable_operations)
                with self.assertRaises(Rejected) as conflict:
                    contender.receive()
                self.assertEqual(conflict.exception.status, Reply.CONFLICT)
            owner.cancel(token)
            session.wait_completion(owner.index, token)

        _, session, duplex = setup_radio("duplex")
        rx = duplex.receive()
        tx = duplex.transmit(b"overlap")
        self.assertEqual(session.wait_completion(0, tx).outcome, Outcome.SENT)
        self.assertEqual(session.next_event(1).token, rx)
        self.assertEqual(duplex.status().state, State.RX)
        duplex.cancel(rx)
        session.wait_completion(0, rx)

        _, session, radio = setup_radio("formats")
        self.assertEqual(radio.capabilities.max_rx, 1024)
        with self.assertRaises(Rejected) as width:
            radio.transmit(bytes(65))
        self.assertEqual(width.exception.status, Reply.RANGE)
        for mode, limit in ((1, 64), (2, 1024)):
            radio.configure(resolve_configuration(radio.capabilities, {key("format"): mode}))
            tx = radio.transmit(bytes(limit))
            self.assertEqual(session.wait_completion(0, tx).outcome, Outcome.SENT)
            rx = radio.receive()
            self.assertEqual(len(session.next_event(1).payload), limit)
            radio.cancel(rx)
            session.wait_completion(0, rx)


class DefensiveWireTest(unittest.TestCase):
    def test_descriptor_faults_via_fragmented_negotiation(self):
        base = Peer("fixed").descriptors[0]
        oqpsk = Peer("oqpsk").descriptors[0]
        offset = 0
        while not (oqpsk[offset] == 10 and oqpsk[offset + 6] & 16):
            offset += 2 + oqpsk[offset + 1]
        length_at = offset + 2 + 10 + 4 + 16  # TLV, annotation, default, UUID
        name_size = oqpsk[length_at]
        name = oqpsk[length_at + 1:length_at + 1 + name_size]
        annotation = record(10, oqpsk[offset + 2:length_at] + bytes((name_size + 1,)) + name)
        bad_key = oqpsk[:offset] + annotation + oqpsk[offset + 2 + oqpsk[offset + 1]:]
        duplicate_field = record(2, b"\x1d" + (b"\x01\x01" + words(1)) * 2)
        empty_family_defaults = record(2, b"\x1d") + record(14, b"\x1d") * 2
        faults = (base[:-1], base + duplicate_field, base[:4] + b"\x01\x00" + base[6:],
                  base + record(192, b"x"), base + record(9, b"\xfe"), bad_key,
                  oqpsk + record(13, NAMESPACE + b"\x09"), empty_family_defaults + base,
                  base + record(13, NAMESPACE + b"\x00\x00\x80"),
                  base + record(13, NAMESPACE + b"\x00\x00\x80\x01\x00"))
        for descriptor in faults:
            with self.subTest(descriptor=descriptor[-27:].hex()):
                link = virtual_link("fixed")
                link.transport.chunk_size = 1
                link.transport.peer.descriptors[0] = descriptor
                session = Session(link)
                with self.assertRaises(ProtocolError):
                    session.negotiate()
                self.assertTrue(session.failed)
        link = virtual_link("fixed")
        link.transport.peer.descriptors[0] = base + record(100, b"future")
        self.assertEqual(Session(link).negotiate()[0].capabilities.name, "Fixed-frequency RX")

    def test_exact_frame_limit_fragmentation_and_oversize_recovery(self):
        peer = Peer("fixed")
        sample = record(128, bytes(250))
        payload = bytes(range(256)) * 14 + bytes(254)
        peer.radios = (replace(peer.radios[0], max_rx=3838, payloads=(payload,), samples=(sample,)),)
        peer.descriptors = [peer.radios[0].descriptor()]
        link = SerialFrames(FixtureSerial(peer, chunk_size=59))
        session = Session(link)
        radio = session.negotiate()[0]
        radio.configure(resolve_configuration(radio.capabilities, {}))
        token = radio.receive()
        packet = session.next_event(1)
        self.assertEqual((packet.token, packet.payload), (token, payload))
        self.assertEqual(len(sample) + 3 + 3 + len(payload), MAX_BODY)
        # DVB-S2 normal 9/10 Kbch = 58192 bits. A raw BBFRAME exceeds this binding.
        link.transport.emit([bytes((2, token, 1, 0)) + bytes(58192 // 8)])
        self.assertEqual(radio.status().state, State.RX)
        self.assertEqual(session.discarded_frames, 1)
        radio.cancel(token)
        session.wait_completion(0, token)

    def test_bad_packets_reserved_events_stale_ids_and_late_completion_events(self):
        for kind in ("oversized", "truncated", "stale", "after-completion", "unsolicited", "reserved"):
            with self.subTest(kind=kind):
                wire, session, radio = setup_radio("fixed")
                token = radio.receive()
                session.next_event(1)
                code = 240 if kind == "reserved" else EventCode.PACKET
                body = pack("<HB", 128, 0) + bytes(128) if kind == "oversized" else b"\x02\x00\x00\xff"
                if kind in ("stale", "after-completion", "unsolicited"):
                    body = b"\x01\x00\x03\x05\x01" + bytes((2 if kind == "stale" else 1,)) + b"p"
                if kind == "after-completion":
                    wire.emit([wire.peer.completion(token, 0, 8)])
                    session.wait_completion(0, token)
                wire.emit([bytes((2, 0 if kind == "unsolicited" else token, code, 0)) + body])
                with self.assertRaises(ProtocolError):
                    session.next_event(1)
                self.assertTrue(session.failed)

    def test_reset_during_configure_queue_exhaustion_and_active_disconnect(self):
        class ResetPeer(Peer):
            def receive(self, raw):
                results = super().receive(raw)
                if raw[2] == Op.CONFIGURE:
                    self.committed.clear()
                    return []
                return results

        wire = FixtureSerial(ResetPeer("fixed"))
        session = Session(SerialFrames(wire))
        radio = session.negotiate()[0]
        config = resolve_configuration(radio.capabilities, {})
        with self.assertRaises(TimeoutError):
            radio.configure(config)
        with self.assertRaises(OSError):
            radio.configure(config)
        self.assertEqual(sum(raw[2] == Op.CONFIGURE for raw in wire.peer.requests), 1)

        wire, session, radio = setup_radio("fixed")
        wire.emit([b"\x02\x00\x02\x00\x00\x00"] * 257)
        with self.assertRaisesRegex(ProtocolError, "queue is full"):
            radio.status()
        self.assertTrue(session.failed)
        self.assertEqual(len(session.events), 256)

        wire, session, radio = setup_radio("fixed")
        radio.receive()
        session.next_event(1)
        wire.connected = False
        with self.assertRaises(OSError):
            session.next_event(1)
        self.assertTrue(session.failed)
