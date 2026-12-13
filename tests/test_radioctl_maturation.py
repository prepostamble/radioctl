import contextlib
from dataclasses import replace
import io
import json
from pathlib import Path
import random
import struct
import tempfile
import unittest
from unittest.mock import patch

from radioctl.apps.cli import main
from radioctl.sim.virtual import DESCRIPTOR, VENDOR, VirtualDevice, VirtualTransport, models
from radioctl.abi import (DEVICE, MAX_BODY, EventCode, Frame, Incompatible, Kind, Metadata, Op, Outcome,
                          ProtocolError, Reply, State, metadata_bytes, tlv)
from radioctl.capabilities import ConfigurationError, Field, make_descriptor, read_descriptor
from radioctl.configuration import parse_value, resolve_configuration
from radioctl.conformance import check
from radioctl.profiles import Profile, validate_profile
from radioctl.registry import describe
from radioctl.session import Rejected, Session
from radioctl.transport import FrameDecoder


PILOT = f"x-{VENDOR.hex}.pilot"
OFFSET = f"x-{VENDOR.hex}.pilot-offset"


class LoggingTransport(VirtualTransport):
    def __init__(self, model):
        super().__init__(VirtualDevice(model=model))
        self.requests = []

    def send(self, request):
        self.requests.append(request)
        super().send(request)


class MaturationTest(unittest.TestCase):
    def cli(self, link, arguments, status=0):
        output, errors = io.StringIO(), io.StringIO()
        with (patch("radioctl.apps.cli.serial_frames", return_value=contextlib.nullcontext(link)),
              contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors)):
            if status:
                with self.assertRaises(SystemExit) as end:
                    main([*arguments, "--direct"])
                self.assertEqual(end.exception.code, status)
            else:
                main([*arguments, "--direct"])
        return output.getvalue(), errors.getvalue()

    def test_golden_frames_and_framing_recovery(self):
        data = json.loads((Path(__file__).parent / "vectors/radioctl-1.1.json").read_text())
        decoder = FrameDecoder()
        for vector in data["descriptors"]:
            caps = read_descriptor(bytes.fromhex(vector["hex"]), minor=1)
            self.assertEqual(caps.max_rx, vector["max_rx"])
            self.assertEqual(caps.families[vector["family"]][1].values, (vector["frequency_hz"],))
            self.assertIn(Op.READ_CONFIG, caps.operations)
        for vector in data["frames"]:
            frame = Frame(vector["kind"], vector["token"], vector["code"], vector["radio"], bytes.fromhex(vector["body"]))
            self.assertEqual(frame.encode().hex(), vector["hex"])
            self.assertEqual(Frame.decode(bytes.fromhex(vector["hex"])), frame)
            wire = b"@" + vector["hex"].encode() + b"\r\n"
            decoded = [result for byte in wire for result in decoder.feed(bytes((byte,)))]
            self.assertEqual(decoded, [frame])
        self.assertEqual(list(decoder.feed(b"@xyz\n@" + b"a" * (2 * MAX_BODY + 50) + wire)), [frame])
        self.assertEqual(decoder.invalid_frames, 2)

    def test_quantities_are_exact_and_contextual(self):
        caps = read_descriptor(models()["fsk"].descriptors[0], minor=1)
        field = caps.families[2][1]
        label = describe(0, 2, field)
        self.assertEqual(parse_value("434.5 MHz", field, label), 434500000)
        for quantity, reason in (("434.5", "invalid_unit"), ("434 MHZ", "invalid_unit"),
                                 ("434.500000000000000000000001 MHz", "unsupported_precision"),
                                 ("5500 MHz", "numeric_overflow"), ("434.501 MHz", "out_of_range")):
            with self.subTest(quantity=quantity), self.assertRaises(ConfigurationError) as error:
                parse_value(quantity, field, label)
            self.assertEqual(error.exception.code, reason)

    def test_unknown_required_and_optional_extensions(self):
        base = models()["lora"].descriptors[0]
        self.assertEqual(read_descriptor(base + tlv(111, b"\x00"), minor=1).name, "Virtual RX-only LoRa")
        for extension in (tlv(9, bytes((222,))), tlv(207, b"x")):
            with self.assertRaises(Incompatible):
                read_descriptor(base + extension, minor=1)

    def test_new_signed_unfamiliar_optional_and_dependent_settings(self):
        radio = Session(LoggingTransport("fsk")).negotiate()[0]
        cap = radio.capabilities
        valid = resolve_configuration(cap, {"frequency": "434.5 MHz", "bit-rate": "19.2 kbit/s",
                                            "tx-power": "-3 dBm", PILOT: True, OFFSET: "1.2 kHz"})
        self.assertEqual(cap.families[2][22].logical(valid.fields[22]), -3)
        self.assertEqual(valid.fields[129], 1200)
        with self.assertRaises(ConfigurationError) as wrong:
            resolve_configuration(cap, {OFFSET: "1.2 kHz"})
        self.assertEqual(wrong.exception.code, "invalid_combination")
        changed = resolve_configuration(cap, {PILOT: False}, base=valid)
        self.assertEqual(changed.fields[129], 0)
        with self.assertRaises(ConfigurationError) as readonly:
            resolve_configuration(cap, {f"x-{VENDOR.hex}.front-end": 1})
        self.assertIn("front-end", str(readonly.exception))

    def test_cli_dry_run_explain_export_get_and_confirm_apply(self):
        link = LoggingTransport("fsk")
        output, _ = self.cli(link, ["config", "explain", "--json"])
        params = json.loads(output)["modulations"]["fsk"]
        self.assertTrue(any(row["name"] == OFFSET and row["unit"] == "Hz" for row in params))
        output, _ = self.cli(link, ["config", "set", "frequency=434.55 MHz", "--dry-run", "--json"])
        self.assertEqual(json.loads(output)["requested"]["parameters"]["frequency"], 434550000)
        self.assertNotIn(Op.CONFIGURE, [frame.code for frame in link.requests])
        output, _ = self.cli(link, ["config", "set", "frequency=434.55 MHz", "--json"])
        self.assertEqual(json.loads(output)["verified"]["parameters"]["frequency"], 434550000)
        output, _ = self.cli(link, ["config", "get", "frequency", "--json"])
        self.assertEqual(json.loads(output)["value"], 434550000)
        output, _ = self.cli(link, ["config", "export"])
        profile = Profile.parse(json.loads(output))
        compatible = validate_profile(profile, Session(link).negotiate()[1])
        self.assertEqual(compatible.configuration.fields[1], 434550000)
        self.assertNotIn(Op.TX, [frame.code for frame in link.requests])

    def test_profile_is_portable_and_flags_manufacturer_tx_policy(self):
        profile = Profile.load(Path("examples/lora-rx.json"))
        for model in ("lora", "restricted"):
            session = Session(LoggingTransport(model))
            radio = session.negotiate()[0]
            config = validate_profile(profile, radio).configuration
            self.assertEqual(config.fields[1], 869618000)
            with self.assertRaises(ConfigurationError) as result:
                validate_profile(replace(profile, requirements={"operations": ["tx"]}), radio)
            self.assertEqual(result.exception.code, "firmware_policy" if model == "restricted" else "unsupported_operation")
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "dup.json"
            path.write_text('{"schema": 1, "schema": 1}')
            with self.assertRaises(ConfigurationError):
                Profile.load(path)

    def test_cli_error_is_structured_with_values_and_units(self):
        link = LoggingTransport("fsk")
        _, error = self.cli(link, ["config", "set", "frequency=450 MHz", "--dry-run", "--json"], status=1)
        info = json.loads(error)
        self.assertEqual(info["error"], "out_of_range")
        self.assertEqual(info["details"]["parameter"], "frequency")
        self.assertEqual(info["details"]["unit"], "Hz")
        self.assertEqual(info["details"]["requested"], 450000000)
        self.assertNotIn(Op.CONFIGURE, [frame.code for frame in link.requests])

    def test_shared_radio_resource_sleep_and_vendor_operations(self):
        link = LoggingTransport("fsk")
        session = Session(link)
        first, second = session.negotiate()
        cfg = resolve_configuration(first.capabilities, {})
        first.configure(cfg)
        second.configure(cfg)
        token = first.receive()
        self.assertIn(Op.RX, second.status().unavailable_operations)
        with self.assertRaises(Rejected) as conflict:
            second.configure(cfg)
        self.assertEqual(conflict.exception.code, "resource_conflict")
        first.cancel(token)
        self.assertEqual(session.wait_completion(0, token).outcome, Outcome.CANCELLED)
        second.sleep()
        self.assertEqual(second.status().state, State.SLEEPING)
        second.configure(cfg)
        self.assertEqual(second.capabilities.vendor_operations[128], (VENDOR, 1))
        extended = second.operate(128, {})
        self.assertEqual(session.wait_completion(1, extended).outcome, Outcome.QUIET)

    def test_conformance_matrix_uses_wire_and_never_transmits(self):
        for model in models():
            link = LoggingTransport(model)
            with self.subTest(model=model):
                outcome = check(link, exercise_rx=model != "legacy")
                self.assertFalse(link.device.transmitted)
                self.assertNotIn(Op.TX, [frame.code for frame in link.requests])
                if model != "legacy":
                    self.assertIn(Op.RX, [frame.code for frame in link.requests])
                    self.assertEqual(outcome["radios"][0]["final_state"], "IDLE")

    def test_apply_never_confirms_an_effective_value_that_differs_from_commit(self):
        class WrongReadback(VirtualDevice):
            def handle(self, raw):
                frames = super().handle(raw)
                request = Frame.decode(raw)
                if request.code == Op.READ_CONFIG and request.body == b"\x01":
                    if request.radio not in self.operations:
                        return [replace(frames[0], body=b"\x00\x00")]
                    reply = bytearray(frames[0].body)
                    reply[4:8] = struct.pack("<I", 868200000)
                    return [replace(frames[0], body=bytes(reply))]
                return frames

        device = WrongReadback(model="lora")
        radio = Session(VirtualTransport(device)).negotiate()[0]
        with self.assertRaisesRegex(ProtocolError, "differs"):
            radio.apply_configuration(resolve_configuration(radio.capabilities, {}))
        self.assertEqual(radio.status().state, State.IDLE)
        self.assertFalse(device.transmitted)

    def test_stale_configuration_event_and_response_fail_the_session(self):
        link = LoggingTransport("fsk")
        session = Session(link)
        radio = session.negotiate()[0]
        config = resolve_configuration(radio.capabilities, {})
        identifier = radio.configure(config)
        token = radio.receive()
        packet = session.next_event(1)
        self.assertEqual(packet.configuration, config)
        body = b"\x01\x00" + metadata_bytes(config_id=identifier + 1)
        link.pending.append(Frame(Kind.EVENT, token, EventCode.OBSERVATION, 0, body).encode())
        with self.assertRaisesRegex(ProtocolError, "stale configuration"):
            session.next_event(1)
        self.assertTrue(session.failed)

        link = LoggingTransport("fsk")
        session = Session(link)
        radio = session.negotiate()[0]
        link.pending.append(Frame(Kind.REPLY, 250, Op.STATUS, 0, b"\x00\x00").encode())
        with self.assertRaisesRegex(ProtocolError, "response identifier"):
            radio.status()
        self.assertTrue(session.failed)

    def test_reset_and_event_queue_overflow_are_terminal(self):
        link = LoggingTransport("fsk")
        session = Session(link)
        radio = session.negotiate()[0]
        radio.configure(resolve_configuration(radio.capabilities, {}))
        token = radio.receive()
        link.connected = False
        with self.assertRaises(OSError):
            radio.cancel(token)
        self.assertTrue(session.failed)
        other = LoggingTransport("fsk")
        second = Session(other)
        receiver = second.negotiate()[0]
        for _ in range(257):
            other.pending.append(Frame(Kind.EVENT, 0, EventCode.OBSERVATION, 0, b"\x04\x00").encode())
        with self.assertRaisesRegex(ProtocolError, "queue is full"):
            receiver.status()
        self.assertTrue(second.failed)

    def test_contradictory_descriptors_and_seeded_parser_mutations(self):
        base = models()["fsk"].descriptors[0]
        with self.assertRaises(ProtocolError):
            read_descriptor(base + tlv(12, b"\x00\x00"), minor=1)
        with self.assertRaisesRegex(ProtocolError, "cyclic"):
            make_descriptor("cycle", 10, 0, {2: (
                Field(1, (1,), default=1, requires=(20, 1)),
                Field(20, (1,), default=1, requires=(1, 1)))},
                {Op.CONFIGURE: (), Op.RX: (), Op.STATUS: (), Op.CANCEL: ()})
        randomizer = random.Random(4292)
        for trial in range(1500):
            sample = bytearray(base[:randomizer.randrange(len(base) + 1)])
            if sample:
                sample[randomizer.randrange(len(sample))] ^= randomizer.randrange(1, 256)
            try:
                read_descriptor(bytes(sample), minor=1)
            except ProtocolError:
                pass
            noise = randomizer.randbytes(trial % 200)
            list(FrameDecoder().feed(noise + b"@000101ff01\r\n"))
