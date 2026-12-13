"""CLI commands that consume the daemon transport."""

from contextlib import ExitStack, contextmanager
import json
import logging
from pathlib import Path
import time

from radioctl import Metadata, Session
from radioctl.daemon_client import Connection, managed_session
from radioctl.ipc import DaemonError


@contextmanager
def open_session(args, open_serial, *, readonly=False, raw_path=None, require_daemon=False):
    if not args.direct:
        with managed_session(args.device, args.socket, readonly=readonly) as session:
            if session is not None:
                if raw_path is not None:
                    raise DaemonError("invalid_request", "Raw serial capture requires --direct")
                yield session
                return
    if require_daemon:
        raise DaemonError("daemon_required", "This command needs a device managed by radioctld")
    with ExitStack() as stack:
        raw = stack.enter_context(raw_path.open("xb")) if raw_path is not None else None
        link = stack.enter_context(open_serial(args.device, raw.write if raw is not None else lambda _: None))
        session = Session(link)
        session.negotiate()
        yield session


def daemon_request(path, method, *, optional=False):
    connection = Connection(path)
    try:
        if not connection.path.exists():
            raise FileNotFoundError(connection.path)
        with connection:
            return connection.request(method)
    except (FileNotFoundError, ConnectionRefusedError) as error:
        if optional and path is None:
            return []
        raise DaemonError("daemon_unavailable", f"No radioctld answering at {connection.path}") from error


def managed_devices(path, *, optional=False):
    """Return cached descriptors from a local daemon without opening its ports."""
    return daemon_request(path, "devices", optional=optional)


def manage(args):
    if args.action == "run":
        from radioctl.daemon import run_daemon
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
        run_daemon(args.device, args.socket)
    elif args.action == "stop":
        daemon_request(args.socket, "stop")
    else:
        devices = managed_devices(args.socket)
        if args.json:
            print(json.dumps(devices))
        else:
            for device in devices:
                status = "online" if device["online"] else "offline"
                extra = device.get("identity", "") if device["online"] else device.get("error") or ""
                print(device["device"], status, extra)


def add_daemon_options(parser):
    access = parser.add_mutually_exclusive_group()
    access.add_argument("--direct", action="store_true", help="open the serial port directly; respects existing ownership")
    access.add_argument("--socket", help="require a daemon at this Unix socket")


def add_commands(parser, add_device):
    daemon = parser.add_parser("daemon", help="run or inspect radioctld")
    actions = daemon.add_subparsers(dest="action", required=True)
    run = actions.add_parser("run", help="run the daemon in the foreground")
    run.add_argument("--device", action="append", required=True, help="serial device path (repeatable)")
    run.add_argument("--socket")
    status = actions.add_parser("status", help="list managed device sessions")
    status.add_argument("--socket")
    status.add_argument("--json", action="store_true")
    actions.add_parser("stop", help="stop the daemon").add_argument("--socket")

    stats = parser.add_parser("stats", help="show shared daemon counters and hardware status")
    add_device(stats)
    stats.add_argument("--fresh", action="store_true", help="also query firmware STATUS")
    stats.add_argument("--watch", action="store_true", help="refresh once per second until interrupted")
    stats.add_argument("--json", action="store_true", help="print JSON Lines")
    subscribe = parser.add_parser("subscribe", help="observe daemon packet and event traffic")
    add_device(subscribe)
    subscribe.add_argument("--seconds", type=int)
    subscribe.add_argument("--once", action="store_true", help="exit after the first packet")
    subscribe.add_argument("--prefix", type=bytes.fromhex, help="filter packets by a hex prefix")
    subscribe.add_argument("--log", type=Path)


def stats_lines(session, radio, args):
    while True:
        stats = session.statistics(radio.index, fresh=args.fresh)
        if args.json:
            print(json.dumps(stats), flush=True)
        else:
            clock = time.strftime("%H:%M:%S", time.localtime(stats["sampled_at"]))
            print(f"{clock}  radio {radio.index}  generation {stats['generation']}  cached counters", flush=True)
            print("  " + "  ".join(f"{key} {value}" for key, value in stats["counts"].items()))
            for key in ("observations", "completions"):
                if stats[key]:
                    print(f"  {key}  " + "  ".join(f"{name} {count}" for name, count in stats[key].items()))
            if status := stats["hardware_status"]:
                age = max(0, stats["sampled_at"] - status["at"])
                print(f"  Hardware STATUS  {status['state']} ({status['source']}, {age:.1f} s old)", flush=True)
                metadata = status["metadata"]
                reported = [(field, metadata[str(field.value)]) for field in
                            (Metadata.ENABLE_PIN, Metadata.DEVICE_ERRORS, Metadata.RECOVERIES, Metadata.DROPPED_PACKETS)
                            if str(field.value) in metadata]
                if reported:
                    print("  " + "  ".join(f"{field.name.lower()} {value}" for field, value in reported), flush=True)
            else:
                print("  No cached hardware STATUS. Use --fresh to query it.", flush=True)
        if not args.watch:
            break
        time.sleep(1)


def subscribe_events(session, radio, args, emit, matches):
    from radioctl import Packet

    session.subscribe(radio.index)
    deadline = None if args.seconds is None else time.monotonic() + args.seconds
    while deadline is None or (remaining := deadline - time.monotonic()) > 0:
        event = session.next_event(None if deadline is None else remaining)
        if event is not None:
            emit(event)
            if args.once and isinstance(event, Packet) and matches(args, event):
                break
