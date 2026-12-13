"""Discover, configure and operate packet radios."""

import argparse
from contextlib import ExitStack, nullcontext, suppress
from errno import EBUSY
from itertools import chain
from pathlib import Path
from types import SimpleNamespace
import json
import sys
import time

from radioctl import (Completion, Configuration, Incompatible, Metadata, Op, Outcome, Packet,
                      ProtocolError, Rejected, Session, State, __version__)
from radioctl.abi import Reply
from radioctl.capabilities import ConfigurationError
from radioctl.configuration import resolve_configuration, resolve_fields, schema_names
from radioctl.discovery import discover as discover_serial, probe
from radioctl.profiles import Profile, validate_profile
from radioctl.registry import family_name
from radioctl.transport import serial_candidates, serial_frames

from .policy_cli import show_tx_policy, wait_for_tx
from . import daemon_cli
from radioctl.daemon_client import DaemonSession
from .records import json_value, wire_event
from .scan import Scanner, Visit
from .config_cli import add_commands, display_capabilities, run_config
from .terminal import duration


def configuration(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    return Configuration(data["family"], {int(key): val for key, val in data["fields"].items()})


def selected(args, radio, transmit=False):
    tx_phy = radio.capabilities.tx_fixed
    if args.tx_phy:
        if tx_phy is None:
            raise ConfigurationError("missing_configuration", "The device advertises no fixed TX PHY")
        return tx_phy
    if args.config is not None:
        return configuration(args.config)
    if args.profile is not None:
        validated = validate_profile(Profile.load(args.profile), radio, status=radio.status())
        args.profile_operations = validated.operations
        command = "tx" if transmit else "rx"
        if command in validated.current_unavailable:
            raise ConfigurationError("unavailable_operation", f"Profile requires unavailable {command}")
        return validated.configuration
    if transmit and tx_phy is not None:
        return tx_phy
    return default_configuration(radio)


def default_configuration(radio):
    if radio.capabilities.supports_readback():
        if snapshot := radio.read_configuration():
            return snapshot.configuration
    try:
        return resolve_configuration(radio.capabilities, {})
    except ConfigurationError as error:
        raise ConfigurationError("missing_configuration",
                                 "Supply --profile or use radioctl config explain for available settings",
                                 cause=error.code) from error


def probe_message(error):
    if isinstance(error, FileNotFoundError):
        return "Serial device not found. Run radioctl list to find its current path."
    if isinstance(error, PermissionError):
        return "Permission denied. Check your account's access to this serial port."
    if isinstance(error, BlockingIOError) or error.errno == EBUSY:
        return "Serial port is busy. Close the other radio session or serial monitor."
    if isinstance(error, TimeoutError):
        return f"{error}. Check that the device is running radioctl-compatible firmware."
    if isinstance(error, Incompatible):
        return f"Incompatible radioctl ABI ({error})"
    if isinstance(error, ProtocolError):
        return f"Radioctl negotiation failed ({error})"
    return str(error)


def discover(args):
    failed = False

    def probe_failed(path, error):
        nonlocal failed
        failed = True
        message = str(error) if args.json else probe_message(error)
        print(f"{path}: {message}", file=sys.stderr)

    owned = [] if args.direct else daemon_cli.managed_devices(args.socket, optional=True)
    managed_paths = {Path(item["device"]).resolve() for item in owned}
    selected = Path(args.device).resolve() if args.device else None
    managed = (item for item in owned if item["online"] and
               (selected is None or Path(item["device"]).resolve() == selected))
    if args.socket or selected in managed_paths:
        direct = ()
    elif selected is not None:
        direct = (probe(args.device),)
    elif managed_paths:
        direct = discover_serial((path for path in serial_candidates() if path.resolve() not in managed_paths),
                                 on_error=probe_failed)
    else:
        direct = discover_serial(on_error=probe_failed)
    devices = chain(
        (SimpleNamespace(path=item["device"], identity=item["identity"], abi=item["abi"], firmware=item["firmware"],
                         radios=[SimpleNamespace(name=name) for name in item["radios"]]) for item in managed),
        direct,
    )
    found = False
    for device in devices:
        found = True
        if args.json:
            print(json.dumps({"device": str(device.path), "identity": device.identity, "abi": device.abi,
                              "firmware": device.firmware, "radios": [radio.name for radio in device.radios]}))
        else:
            print(device.path, device.identity, f"ABI {device.abi[0]}.{device.abi[1]}", f"{len(device.radios)} radio(s)")
    if not found and not args.json:
        if owned:
            message = "No compatible radios online. Check radioctl daemon status for managed devices."
        else:
            message = ("No compatible radios found. See the serial port messages above." if failed else
                       "No USB serial ports found. Check the radio's USB connection and try again.")
        print(message, file=sys.stderr)


def display_caps(device, radio):
    print(json.dumps({"identity": device.identity, "abi": device.version,
                      "firmware": device.firmware_version, "radio": radio.index,
                      "capabilities": radio.capabilities}, default=json_value, indent=2))


def display_metadata(values):
    return {(Metadata(key).name.lower() if key in Metadata._value2member_map_ else str(key)): value
            for key, value in values.items()}


def check_available(radio, operation):
    radio.capabilities.require_operation(operation)
    if radio.capabilities.minor == 2:
        status = radio.status()
        if operation in status.unavailable_operations or status.state in (State.DISABLED, State.FAULT):
            raise ConfigurationError("unavailable_operation", f"{operation.name} is currently unavailable",
                                     operation=operation.name.lower(), state=status.state.name)


def start_rx(radio, config, timeout=5, print_ready=True, arguments=None):
    check_available(radio, Op.RX)
    radio.capabilities.encode_configuration(config, Op.RX)
    identifier = radio.prepare_configuration(config)
    token = radio.operate(Op.RX, arguments or {})
    try:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status = radio.status()
            if status.state == State.RX:
                if radio.capabilities.supports_readback(effective=True):
                    active = radio.read_configuration(effective=True)
                    if active is None or (identifier is not None and active.identifier != identifier) or active.configuration != config:
                        raise OSError("RX did not confirm the requested effective configuration")
                if print_ready:
                    print("RX READY", file=sys.stderr, flush=True)
                return token
            if status.state in (State.FAULT, State.DISABLED):
                raise OSError(f"RX startup failed ({status.state.name}, {status.metadata})")
            time.sleep(0.05)
        raise TimeoutError("Radio did not enter continuous RX")
    except (OSError, KeyboardInterrupt):
        cancel(radio, token)
        raise


def cancel(radio, token):
    if not radio.session.failed:
        with suppress(Rejected):
            radio.cancel(token)


def receive(args, radio, emit, visual=None):
    radio.capabilities.require_operation(Op.RX)
    config = selected(args, radio)
    token = start_rx(radio, config, print_ready=visual is None, arguments=getattr(args, "profile_operations", {}).get(Op.RX))
    deadline = float("inf") if args.seconds is None else time.monotonic() + args.seconds
    try:
        if visual is not None:
            visual.monitor(config)
        while (remaining := deadline - time.monotonic()) > 0:
            event = radio.session.next_event(min(remaining, 0.5))
            if event is not None and (event.radio, event.token) == (radio.index, token):
                emit(event)
                if isinstance(event, Completion):
                    raise OSError(f"RX ended ({Outcome._value2member_map_.get(event.outcome, event.outcome)!r})")
                if args.once and isinstance(event, Packet) and matches(args, event):
                    return
            if visual is not None:
                visual.tick()
        if args.once:
            raise TimeoutError("No matching packet received")
    finally:
        cancel(radio, token)


def transmit(args, radio, emit):
    check_available(radio, Op.TX)
    config = selected(args, radio, transmit=True)
    if args.hex:
        digits = sum(char not in " \t\r\n\v\f" for char in args.payload)
        if digits % 2:
            raise ValueError("Hex payload contains an incomplete byte")
        size = digits // 2
    else:
        size = sum(1 + (point >= 0x80) + (point >= 0x800) + (point >= 0x10000) for point in map(ord, args.payload))
    radio.capabilities.validate_tx_size(config, size)
    payload = bytes.fromhex(args.payload) if args.hex else args.payload.encode()
    wait = getattr(args, "wait", False)
    if radio.capabilities.tx_airtime is not None:
        while True:
            status = radio.tx_policy(size)
            if not status.armed or status.fault:
                message = ("Device has a TX timing fault" if status.fault else
                           "Device TX gate is closed; check radioctl tx-policy")
                raise ConfigurationError("firmware_policy", message)
            if not status.retry_ms:
                break
            if not wait:
                reason = "Startup quarantine" if status.quarantine else "Firmware deferred TX"
                raise ConfigurationError("airtime_deferred",
                                         f"{reason}. Check again in {duration(status.retry_ms)}.",
                                         retry_ms=status.retry_ms, reboot_quarantine=status.quarantine)
            wait_for_tx(args, status.retry_ms, quarantine=status.quarantine)
    rx_token = start_rx(radio, config, print_ready=False, arguments=getattr(args, "profile_operations", {}).get(Op.RX)) \
        if radio.capabilities.tx_requires_rx else None
    try:
        if rx_token is None:
            radio.prepare_configuration(config)
        while True:
            try:
                token = radio.transmit(payload)
                break
            except Rejected as error:
                if not wait or error.code != "airtime_deferred":
                    raise
                wait_for_tx(args, error.details["retry_ms"])
        deadline = time.monotonic() + 3
        while (remaining := deadline - time.monotonic()) > 0:
            event = radio.session.next_event(remaining)
            if isinstance(event, Completion) and event.token == token and event.radio == radio.index:
                emit(event)
                if event.outcome != Outcome.SENT:
                    raise OSError(f"TX failed ({event.outcome})")
                return
        raise TimeoutError("No TX completion; check radio before retrying")
    finally:
        if rx_token is not None:
            cancel(radio, rx_token)


def visits(args, radio):
    if args.profile is not None:
        profile = Profile.load(args.profile)
        validated = validate_profile(profile, radio, status=radio.status())
        if "acquire" in validated.current_unavailable:
            raise ConfigurationError("unavailable_operation", "Acquisition is currently unavailable")
        parameters = validated.operations.get(Op.ACQUIRE)
        if parameters is None:
            parameters = default_acquisition(radio, validated.configuration)
        return [Visit(profile.name, validated.configuration, parameters)]
    if args.schedule is not None:
        data = json.loads(args.schedule.read_text(encoding="utf-8"))
        choices = {
            name: Visit(name, Configuration(entry["family"], {int(k): v for k, v in entry["fields"].items()}),
                        {int(k): v for k, v in entry["acquisition"].items()}, entry.get("dwell_ms", 0))
            for name, entry in data["profiles"].items()
        }
        order = args.order.split(",") if args.order else data["order"]
        return [choices[name] for name in order]
    configuration = default_configuration(radio)
    return [Visit("default", configuration, default_acquisition(radio, configuration))]


LORA_ACQUISITION_DEFAULTS = {"acquisition-window": 250, "cad-symbols": 2, "cad-peak": 22, "cad-minimum": 10}


def default_acquisition(radio, config):
    caps = radio.capabilities
    caps.require_operation(Op.ACQUIRE)
    schema = caps.operations[Op.ACQUIRE]
    fallback = {}
    if family_name(config.family) == "lora":
        for name, field in schema_names(schema, 1, Op.ACQUIRE).items():
            value = LORA_ACQUISITION_DEFAULTS.get(name)
            if field.default is None and field.requires is None and field.kind == 0 and field.accepts(value):
                fallback[name] = value
    try:
        return resolve_fields(schema, fallback, 1, Op.ACQUIRE)
    except ConfigurationError as error:
        if error.code != "missing_parameter":
            raise
        raise ConfigurationError(error.code, f"{error}. Use --profile with acquire settings or --schedule.",
                                 **error.details) from error


def matches(args, event):
    return args.prefix is None or event.payload.startswith(args.prefix)


def classify(args, event):
    for label, prefix in getattr(args, "classifiers", ()):
        if event.payload.startswith(prefix):
            return label
    return None


def label_prefix(value):
    label, separator, prefix = value.partition("=")
    if not label or not separator or not prefix:
        raise argparse.ArgumentTypeError("Use LABEL=HEX for a payload-prefix class")
    return label, bytes.fromhex(prefix)


def read_rssi(args, radio):
    radio.capabilities.encode_arguments(Op.RSSI, {})
    if radio.capabilities.minor == 2 and Op.RX not in radio.capabilities.operations:
        if args.config is not None or args.profile is not None:
            radio.prepare_configuration(selected(args, radio))
        print(json.dumps(display_metadata(radio.diagnostics(Op.RSSI)), default=json_value))
        return
    config = selected(args, radio)
    token = start_rx(radio, config, print_ready=False, arguments=getattr(args, "profile_operations", {}).get(Op.RX))
    try:
        for _ in range(5):
            try:
                print(json.dumps(display_metadata(radio.diagnostics(Op.RSSI)), default=json_value))
                return
            except Rejected as error:
                if error.status != Reply.BUSY:
                    raise
                time.sleep(0.05)
        raise TimeoutError("No RSSI observation")
    finally:
        cancel(radio, token)


def operate(args):
    with ExitStack() as stack:
        observing_rssi = args.command == "rssi" and not (args.config or args.profile or args.tx_phy)
        writes = (args.command in ("rx", "scan", "tx", "rssi") or
                  args.command == "tx-policy" and args.arm or
                  args.command == "config" and args.action in ("apply", "set", "edit") and not args.dry_run)
        session = stack.enter_context(daemon_cli.open_session(
            args, serial_frames, readonly=not writes, raw_path=getattr(args, "raw", None),
            require_daemon=args.command in ("stats", "subscribe"),
        ))
        radios = session.negotiate()
        if not 0 <= args.radio < len(radios):
            raise ValueError("Radio index is out of range; use radioctl caps or find")
        radio = radios[args.radio]
        if writes and not observing_rssi and isinstance(session, DaemonSession):
            session.claim(radio.index)
        scanner = None
        if args.command == "scan":
            check_available(radio, Op.ACQUIRE)
            scanner = Scanner(radio, visits(args, radio), adaptive=args.adaptive, retries=args.retries)
        log_path = getattr(args, "log", None)
        log = stack.enter_context(log_path.open("x", encoding="utf-8")) if log_path is not None else None
        visual = None
        print_events = True
        if getattr(args, "visual", False):
            from .terminal import is_terminal
            from .visual import RadioVisual
            terminal = sys.stderr if is_terminal(sys.stderr) else sys.stdout
            if is_terminal(terminal):
                visual = stack.enter_context(RadioVisual(terminal, radio, args.seconds, log=args.log, raw=args.raw))
                print_events = not is_terminal(sys.stdout)

        def emit(event, profile=None):
            packet = isinstance(event, Packet)
            matching = not packet or matches(args, event)
            label = classify(args, event) if packet and matching else None
            if visual is not None:
                visual.event(event, profile, label, matching=matching)
            if matching and (log is not None or print_events):
                row = wire_event(event, profile, label)
                if log is not None:
                    log.write(row + "\n")
                if print_events:
                    print(row, flush=True)

        if args.command in ("caps", "info"):
            display_caps(session, radio)
        elif args.command == "capabilities":
            if args.json:
                display_caps(session, radio)
            else:
                display_capabilities(session, radio)
        elif args.command == "config":
            run_config(args, radio)
        elif args.command == "status":
            status = radio.status()
            print(json.dumps({"state": status.state.name, "metadata": display_metadata(status.metadata),
                              "discarded_transport_frames": session.discarded_frames},
                             default=json_value))
        elif args.command == "tx-policy":
            show_tx_policy(args, radio)
        elif args.command == "stats":
            daemon_cli.stats_lines(session, radio, args)
        elif args.command == "subscribe":
            daemon_cli.subscribe_events(session, radio, args, emit, matches)
        elif args.command == "rssi":
            if isinstance(session, DaemonSession) and observing_rssi:
                try:
                    fields = radio.diagnostics(Op.RSSI)
                except Rejected as error:
                    if error.status != Reply.BUSY or radio.status().state != State.IDLE:
                        raise
                    session.claim(radio.index)
                else:
                    print(json.dumps(display_metadata(fields), default=json_value))
                    return
            read_rssi(args, radio)
        elif args.command == "rx":
            receive(args, radio, emit, visual)
        elif args.command == "tx":
            transmit(args, radio, emit)
        elif scanner is not None:
            def handle_event(visit, event):
                emit(event, visit.name)

            if visual is not None:
                visual.scan(scanner)
                scanner.run(args.seconds, handle_event, lambda _: visual.tick())
            else:
                try:
                    scanner.run(args.seconds, handle_event)
                except KeyboardInterrupt:
                    pass
                print(json.dumps(scanner.stats, default=json_value), file=sys.stderr)


def add_device(parser):
    daemon_cli.add_daemon_options(parser)
    parser.add_argument("--device", default="/dev/ttyACM0")
    parser.add_argument("--radio", type=int, default=0)


def add_config(parser):
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--config", type=Path, help="generic JSON PHY")
    options.add_argument("--profile", type=Path, help="portable JSON profile")
    options.add_argument("--tx-phy", action="store_true", help="use the device-advertised fixed TX PHY")


def main(argv=None):
    from radioctl.sim.virtual import virtual_link, virtual_names

    parser = argparse.ArgumentParser(prog="radioctl", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version",
                        version=f"radioctl {__version__}\nEntry point  {Path(sys.argv[0]).absolute()}\n"
                                f"Package      {Path(__file__).resolve().parents[1]}")
    commands = parser.add_subparsers(dest="command", required=True)
    find = commands.add_parser("find", aliases=["list"], help="discover conforming serial devices")
    find.add_argument("--device")
    daemon_cli.add_daemon_options(find)
    find.add_argument("--json", action="store_true", help="emit device identity and available radios as JSONL")
    conformance = commands.add_parser("conformance", help="check a device without transmitting")
    add_device(conformance)
    conformance.add_argument("--virtual", choices=virtual_names())
    conformance.add_argument("--exercise-rx", action="store_true", help="verify a configuration using a temporary RX operation")
    conformance.add_argument("--profile", type=Path, help="configuration to verify with --exercise-rx")
    conformance.add_argument("--json", action="store_true")
    add_commands(commands, add_device)
    daemon_cli.add_commands(commands, add_device)
    policy = commands.add_parser("tx-policy", help="query device TX timing and operating gate")
    add_device(policy)
    choice = policy.add_mutually_exclusive_group()
    choice.add_argument("--length", type=int, help="requested packet length for the airtime estimate")
    choice.add_argument("--arm", action="store_true", help="latch the device TX gate until reboot")
    policy.add_argument("--confirm-rf-compliance", action="store_true",
                        help="confirm authorisation and RF verification for this hardware")
    output = policy.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="write raw policy data and structured errors")
    output.add_argument("--human", action="store_true", help="show readable policy status even outside a terminal")
    for name in ("caps", "info", "capabilities", "status", "rssi", "rx", "tx", "scan"):
        command = commands.add_parser(name)
        add_device(command)
        if name == "capabilities":
            command.add_argument("--json", action="store_true", help="show the raw capability data as JSON")
        if name in ("rx", "tx", "rssi"):
            add_config(command)
        if name in ("rx", "tx", "rssi", "scan"):
            command.add_argument("--json", action="store_true", help="write structured errors")
        if name in ("rx", "scan"):
            command.add_argument("--seconds", type=int, help="run for this many seconds (default: until interrupted)")
            command.add_argument("--visual", action="store_true", help="show live radio activity in the terminal")
            command.add_argument("--log", type=Path)
            command.add_argument("--raw", type=Path)
            command.add_argument("--prefix", type=bytes.fromhex, help="filter output on a payload hex prefix")
            command.add_argument("--classify", dest="classifiers", action="append", type=label_prefix,
                                 default=[], metavar="LABEL=HEX", help="label packets by payload prefix")
        if name == "rx":
            command.add_argument("--once", action="store_true")
        if name == "tx":
            command.add_argument("payload")
            command.add_argument("--hex", action="store_true")
            command.add_argument("--wait", action="store_true", help="wait for firmware-reported airtime availability")
        if name == "scan":
            selection = command.add_mutually_exclusive_group()
            selection.add_argument("--schedule", type=Path, help="generic JSON schedule")
            selection.add_argument("--profile", type=Path, help="portable single-profile acquisition")
            command.add_argument("--order", help="override the order in --schedule with comma-separated profile names")
            command.add_argument("--adaptive", action="store_true", help="give productive profiles one extra quiet visit")
            command.add_argument("--retries", type=int, default=0, help="retry a visit after the device returns to idle")
    args = parser.parse_args(argv)
    if args.command == "scan" and args.order and args.schedule is None:
        parser.error("--order requires --schedule")
    if args.command == "tx-policy" and args.arm != args.confirm_rf_compliance:
        parser.error("Use --arm and --confirm-rf-compliance together")
    if getattr(args, "seconds", None) is not None and args.seconds < 1:
        parser.error("--seconds must be positive")
    try:
        if args.command in ("find", "list"):
            discover(args)
        elif args.command == "conformance":
            from radioctl.conformance import check
            if args.profile is not None and not args.exercise_rx:
                raise ConfigurationError("invalid_input", "--profile requires --exercise-rx")
            source = (nullcontext(Session(virtual_link(args.virtual))) if args.virtual else
                      daemon_cli.open_session(args, serial_frames, readonly=not args.exercise_rx))
            with source as session:
                if args.exercise_rx and isinstance(session, DaemonSession):
                    session.claim(args.radio)
                report = check(session, exercise_rx=args.exercise_rx,
                               profile=Profile.load(args.profile) if args.profile else None, radio_index=args.radio)
            if args.json:
                print(json.dumps(report, indent=2))
            else:
                print(f"{report['identity']} passed discovery and status for {len(report['radios'])} radio(s)")
                if args.exercise_rx:
                    print("Configuration exercise passed. Radio returned to idle.")
        elif args.command == "daemon":
            daemon_cli.manage(args)
        else:
            operate(args)
    except KeyboardInterrupt:
        return
    except (OSError, ValueError, KeyError, TypeError, EOFError) as error:
        if getattr(args, "json", False):
            fallback = "timeout" if isinstance(error, TimeoutError) else "transport_failure" if isinstance(error, OSError) else "invalid_input"
            parser.exit(1, json.dumps({"error": getattr(error, "code", fallback), "message": str(error),
                                       "details": getattr(error, "details", {})}, default=json_value) + "\n")
        details = getattr(error, "details", {})
        context = "".join(f"  {key.title()}: {details[key]}\n" for key in ("requested", "permitted", "unit") if key in details)
        message = str(error)
        if args.command in ("find", "list") and isinstance(error, OSError):
            message = f"{args.device}: {probe_message(error)}" if args.device else probe_message(error)
        parser.exit(1, f"radioctl: {message}\n{context}")
