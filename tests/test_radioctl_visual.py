from contextlib import contextmanager, redirect_stderr, redirect_stdout
from io import StringIO
from itertools import count
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from radioctl.apps.cli import main
from radioctl.apps.scan import Scanner
from radioctl.apps.visual import RadioVisual
from radioctl.sim.virtual import virtual_link
from radioctl import Metadata, Op, Packet, Session, resolve_configuration


class Terminal(StringIO):
    def isatty(self):
        return True


def run_cli(link, arguments, stdout, stderr):
    @contextmanager
    def open_link(path, raw):
        raw(b"@000102ff01\r\n")
        yield link

    with (redirect_stdout(stdout), redirect_stderr(stderr), patch.dict("os.environ", TERM="xterm", NO_COLOR="1"),
          patch("radioctl.apps.cli.serial_frames", open_link)):
        main([*arguments, "--direct"])


class RadioVisualTest(unittest.TestCase):
    def test_tty_dashboard_preserves_capture_files_and_wire_requests(self):
        normal, visual = virtual_link("oqpsk"), virtual_link("oqpsk")
        console = Terminal()
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "events.jsonl"
            raw = Path(directory) / "serial.raw"
            output, errors = StringIO(), StringIO()
            common = ["rx", "--once", "--prefix", "4188", "--classify", "Beacon=4188"]
            run_cli(normal, common, output, errors)
            run_cli(visual, [*common, "--visual", "--log", str(log), "--raw", str(raw)], console, console)
            from_log = json.loads(log.read_text())
            from_output = json.loads(output.getvalue())
            del from_log["at"], from_output["at"]
            self.assertEqual(from_log, from_output)
            self.assertEqual(raw.read_bytes(), b"@000102ff01\r\n")
        text = console.getvalue()
        self.assertIn("RX 1", text)
        self.assertIn("channel 11", text)
        self.assertIn("Last packet  11 B  Beacon", text)
        self.assertIn("Complete", text)
        self.assertIn("\x1b[?25h\x1b[?1049l", text)
        self.assertNotIn("dBm", text)
        self.assertNotIn("SNR", text)
        self.assertNotIn("payload_hex", text)
        self.assertEqual(visual.transport.peer.requests, normal.transport.peer.requests)

    def test_stdout_pipe_keeps_jsonl_and_fully_redirected_output_has_no_escapes(self):
        for stderr in (Terminal(), StringIO()):
            with self.subTest(terminal=stderr.isatty()):
                output = StringIO()
                run_cli(virtual_link("gapped"), ["rx", "--visual", "--once"], output, stderr)
                event = json.loads(output.getvalue())
                self.assertEqual(event["event"], "Packet")
                self.assertEqual(event["metadata"]["rssi_half_dbm"], -207)
                if stderr.isatty():
                    self.assertIn("-103.5 dBm", stderr.getvalue())
                    self.assertIn("SNR -0.75 dB", stderr.getvalue())
                    self.assertNotIn("\x1b[1;36m", stderr.getvalue())
                else:
                    self.assertEqual(stderr.getvalue(), "RX READY\n")
                self.assertNotIn("\x1b", output.getvalue())

    def test_scan_uses_existing_scheduler_and_shows_all_profiles_in_summary(self):
        run = Scanner.run

        def bounded_run(scanner, seconds, on_event, on_tick):
            ticks = iter(range(10_000))
            run(scanner, seconds, on_event, on_tick, clock=lambda: next(ticks) / 50)

        link = virtual_link("lora-scan")
        console = Terminal()
        names = ("Alpha", "Beta", "Gamma", "Delta")
        entry = {"family": 1, "fields": {1: 869618000, 2: 125000, 3: 7, 4: 5, 5: 18, 6: 8},
                 "acquisition": {1: 250, 2: 2, 3: 22, 4: 10}}
        with (tempfile.TemporaryDirectory() as directory, patch.object(Scanner, "run", bounded_run),
              patch.object(link, "send", wraps=link.send) as send):
            schedule = Path(directory) / "schedule.json"
            schedule.write_text(json.dumps({"order": names, "profiles": dict.fromkeys(names, entry)}))
            run_cli(link, ["scan", "--visual", "--seconds", "1", "--schedule", str(schedule)], console, console)
        final = console.getvalue().split("\x1b[?1049l")[-1]
        self.assertIn("Order  Alpha > Beta > Gamma > Delta", final)
        for name in names:
            self.assertIn(f"{name}  lora  869.618 MHz", final)
        self.assertIn("Visits", final)
        self.assertIn("Last scan cycle", final)
        operations = {call.args[0].code for call in send.call_args_list}
        self.assertIn(Op.ACQUIRE, operations)
        self.assertNotIn(Op.STATUS, operations)
        self.assertFalse(link.device.transmitted)

    def test_scan_without_duration_continues_past_thirty_seconds_and_cancels(self):
        run = Scanner.run

        def interrupt_later(scanner, seconds, on_event, on_tick=lambda scanner: None):
            self.assertIsNone(seconds)
            clock = count().__next__

            def handle_event(visit, event):
                on_event(visit, event)
                if isinstance(event, Packet) and clock() > 30:
                    raise KeyboardInterrupt

            run(scanner, seconds, handle_event, on_tick, clock=clock)

        for visual in (False, True):
            with self.subTest(visual=visual):
                link = virtual_link("lora-scan")
                output = Terminal() if visual else StringIO()
                errors = output if visual else StringIO()
                args = ["scan", "--profile", "examples/lora-acquire.json"]
                if visual:
                    args.append("--visual")
                with (patch.object(Scanner, "run", interrupt_later),
                      patch.object(link, "send", wraps=link.send) as send):
                    run_cli(link, args, output, errors)
                self.assertEqual(send.call_args.args[0].code, Op.CANCEL)
                if visual:
                    self.assertIn("Stopped", output.getvalue().split("\x1b[?1049l")[-1])
                else:
                    totals = next(iter(json.loads(errors.getvalue()).values()))
                    self.assertGreater(totals["counts"]["attempts"], 2)

    def test_rates_tick_during_silence_and_optional_zero_signal_is_visible(self):
        radio = Session(virtual_link("gapped")).negotiate()[0]
        config = resolve_configuration(radio.capabilities, {})
        view = RadioVisual(StringIO(), radio, None)
        with patch("radioctl.apps.visual.time.monotonic", return_value=10) as timer:
            view.monitor(config)
            view.event(Packet(0, 1, b"abc", {Metadata.SNR_QUARTER_DB: 0}), None, None)
            timer.return_value = 10.5
            view.tick()
            self.assertEqual(list(view.history[None]), [])
            timer.return_value = 11
            view.tick()
            timer.return_value = 12
            view.tick()
            self.assertEqual(list(view.history[None]), [1, 0])
            screen = "\n".join(view.screen(80))
            self.assertIn("RX 1", screen)
            self.assertIn("0.0 pkt/s", screen)
            self.assertIn("SNR +0 dB", screen)
            self.assertNotIn("dBm", screen)
            view.event(Packet(0, 1, b"def", {Metadata.SIGNAL_RSSI_HALF_DBM: -191}), None, None)
            self.assertIn("-95.5 dBm", view.packet_line())

    def test_terminal_restored_on_rx_error_and_ctrl_c(self):
        for error, title in ((OSError("Disconnected"), "Ended with error"), (KeyboardInterrupt(), "Stopped")):
            with self.subTest(error=error):
                output = Terminal()
                with patch("radioctl.apps.cli.start_rx", side_effect=error):
                    if isinstance(error, OSError):
                        with self.assertRaises(SystemExit) as result:
                            run_cli(virtual_link("fixed"), ["rx", "--visual"], output, output)
                        self.assertEqual(result.exception.code, 1)
                    else:
                        run_cli(virtual_link("fixed"), ["rx", "--visual"], output, output)
                self.assertIn("\x1b[?25h\x1b[?1049l", output.getvalue())
                self.assertIn(title, output.getvalue().split("\x1b[?1049l")[-1])
