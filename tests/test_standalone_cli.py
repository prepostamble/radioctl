import argparse
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from radioctl import Configuration, Op, Session, __version__
from radioctl.apps.cli import main, selected, visits
from radioctl.apps.policy_cli import wait_for_tx
from radioctl.capabilities import ConfigurationError, make_descriptor, read_descriptor
from radioctl.sim.virtual import VirtualDevice, VirtualTransport, lora, virtual_link
from radioctl.tx_policy import AirtimePolicy, AirtimeStatus


def airtime_device():
    original = read_descriptor(lora(restricted=True, scanning=True).descriptors[0])
    families = {code: fields.values() for code, fields in original.families.items()}
    operations = {code: fields.values() for code, fields in original.operations.items()}
    operations[Op.TX_POLICY] = ()
    policy = AirtimePolicy("test-burst", 869400000, 869650000, 100, 3600000, 3961012, 10, 40)
    fixed = Configuration(1, {**original.tx_fixed.fields, 1: 869525000})
    descriptor = make_descriptor("Capability test radio", 255, 32, families, operations,
                                 original.metadata, original.observations, tx_fixed=fixed,
                                 tx_limits=(0, 0), tx_requires_rx=True, max_request=42, tx_airtime=policy)
    return VirtualTransport(VirtualDevice(descriptor, model="restricted"))


class StandaloneTest(unittest.TestCase):
    def test_scan_uses_advertised_configuration_and_acquisition_defaults(self):
        radio, = Session(virtual_link("lora-scan")).negotiate()
        visit, = visits(SimpleNamespace(profile=None, schedule=None, order=None), radio)
        self.assertEqual(visit.configuration.fields[2], 125000)
        radio.capabilities.encode_arguments(Op.ACQUIRE, visit.arguments)

    def test_scan_supplies_missing_lora_acquisition_defaults(self):
        radio, = Session(virtual_link("lora-scan")).negotiate()
        caps = radio.capabilities
        args = SimpleNamespace(profile=None, schedule=None, order=None)
        fields = {key: replace(field, default=None) for key, field in caps.operations[Op.ACQUIRE].items()}
        for window in (None, 900):
            with self.subTest(advertised_window=window):
                fields[1] = replace(fields[1], default=window)
                radio.capabilities = replace(caps, operations={**caps.operations, Op.ACQUIRE: fields})
                visit, = visits(args, radio)
                self.assertEqual(visit.arguments, {1: window or 250, 2: 2, 3: 22, 4: 10})
                radio.capabilities.encode_arguments(Op.ACQUIRE, visit.arguments)

        fields[2] = replace(fields[2], values=(4, 8, 16))
        with self.assertRaisesRegex(ConfigurationError, "Use --profile"):
            visits(args, radio)

    def test_schedule_order_and_single_receive_profile(self):
        radio, = Session(virtual_link("lora-scan")).negotiate()
        schedule = Path("examples/lora-schedule.json")
        plan = visits(SimpleNamespace(profile=None, schedule=schedule, order="narrow,wide,narrow"), radio)
        self.assertEqual([visit.name for visit in plan], ["narrow", "wide", "narrow"])
        args = argparse.Namespace(tx_phy=False, config=None, profile=Path("examples/lora-rx.json"))
        self.assertEqual(selected(args, radio).fields[2], 62500)

    def test_fixed_transmit_configuration_comes_from_the_device(self):
        radio, = Session(virtual_link("restricted")).negotiate()
        args = argparse.Namespace(tx_phy=False, config=None, profile=None)
        self.assertEqual(selected(args, radio, transmit=True), radio.capabilities.tx_fixed)

    def test_capabilities_reads_named_settings_and_preserves_raw_json(self):
        link = airtime_device()
        text = StringIO()
        with patch("radioctl.apps.cli.serial_frames", return_value=nullcontext(link)), redirect_stdout(text):
            main(["capabilities", "--direct"])

        for line in ("Packet limits  RX 255 bytes   TX 32 bytes", "Request body limit  42 bytes",
                     "frequency  869.525 MHz", "sync-word  0x12", "coding-rate-denominator  4/5",
                     "Duty cycle  10%", "Startup quarantine  1 h 6 min 1.012 s", "Operation acquire",
                     "Configuration readback  committed, effective", "config-id", "cad-done, activity"):
            self.assertIn(line, text.getvalue())

        link = airtime_device()
        raw = StringIO()
        with patch("radioctl.apps.cli.serial_frames", return_value=nullcontext(link)), redirect_stdout(raw):
            main(["capabilities", "--direct", "--json"])
        capabilities = json.loads(raw.getvalue())["capabilities"]
        self.assertEqual(capabilities["tx_fixed"]["fields"]["1"], 869525000)
        self.assertEqual(capabilities["tx_airtime"]["quarantine_ms"], 3961012)
        self.assertEqual(capabilities["observations"], airtime_device().device.caps(0).observations)

    def test_list_reports_missing_ports_and_distinguishes_probe_errors(self):
        stdout, stderr = StringIO(), StringIO()
        with (patch("radioctl.discovery.serial_candidates", return_value=()),
              redirect_stdout(stdout), redirect_stderr(stderr)):
            main(["list", "--direct"])
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("No USB serial ports found", stderr.getvalue())

        stdout, stderr = StringIO(), StringIO()
        paths = ("/dev/ttyACM0", "/dev/ttyACM1", "/dev/ttyACM2")
        errors = (PermissionError("permission denied"), TimeoutError("HELLO timed out"),
                  BlockingIOError("busy"))
        with (patch("radioctl.discovery.serial_candidates", return_value=paths),
              patch("radioctl.discovery.probe", side_effect=errors),
              redirect_stdout(stdout), redirect_stderr(stderr)):
            main(["list", "--direct"])
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("/dev/ttyACM0: Permission denied", stderr.getvalue())
        self.assertIn("/dev/ttyACM1: HELLO timed out", stderr.getvalue())
        self.assertIn("/dev/ttyACM2: Serial port is busy", stderr.getvalue())

    def test_policy_human_output_and_redirected_json(self):
        status = AirtimeStatus(False, True, False, 0, 0, 3961012, 80, 400)
        for options, tty, readable in ((["--human"], False, True), ([], False, False),
                                       ([], True, True), (["--json"], True, False)):
            with self.subTest(options=options, tty=tty):
                output = StringIO()
                with (patch("radioctl.apps.cli.serial_frames", return_value=nullcontext(airtime_device())),
                      patch("radioctl.session.Radio.tx_policy", return_value=status),
                      patch.object(output, "isatty", return_value=tty), redirect_stdout(output)):
                    main(["tx-policy", "--direct", "--length", "32", *options])
                if readable:
                    self.assertIn("TX gate  Closed", output.getvalue())
                    self.assertIn("Startup quarantine, 1 h 6 min 1.012 s remaining", output.getvalue())
                    self.assertIn("Packet estimate  80 ms for 32 bytes", output.getvalue())
                else:
                    self.assertEqual(json.loads(output.getvalue())["retry_ms"], 3961012)

    def test_wait_feedback_keeps_json_mode_quiet(self):
        stderr = StringIO()
        with patch("radioctl.apps.policy_cli.time.sleep") as sleep, redirect_stderr(stderr):
            wait_for_tx(SimpleNamespace(json=False), 3961000, quarantine=True)
            wait_for_tx(SimpleNamespace(json=True), 100)
        self.assertEqual(stderr.getvalue(), "Startup quarantine. Checking again in 1 h 6 min 1 s.\n")
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [3961, 0.1])

    def test_version_reports_entry_point_and_package(self):
        stdout = StringIO()
        with redirect_stdout(stdout), self.assertRaises(SystemExit) as exited:
            main(["--version"])
        self.assertEqual(exited.exception.code, 0)
        self.assertIn(f"radioctl {__version__}", stdout.getvalue())
        self.assertIn("Entry point", stdout.getvalue())
        self.assertIn("Package", stdout.getvalue())
