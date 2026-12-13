"""Human and machine-readable transmit policy status."""

import json
import sys
import time

from radioctl import Op

from .records import json_value
from .terminal import duration


def show_tx_policy(args, radio):
    caps = radio.capabilities
    caps.require_operation(Op.TX)
    policy = caps.tx_airtime
    runtime = None
    if policy is None:
        if args.arm:
            caps.require_operation(Op.TX_POLICY)
        result = {"policy": "fixed-guard" if caps.tx_quiet_ms else "device-managed",
                  "quiet_ms": caps.tx_quiet_ms}
    else:
        runtime = radio.tx_policy(args.length, arm=args.arm)
        result = {"policy": policy.name, "limits": policy, **vars(runtime)}

    if args.json or not (args.human or sys.stdout.isatty()):
        print(json.dumps({**result, "effective_tx": caps.tx_fixed}, default=json_value))
        return

    print(f"TX policy  {result['policy']}")
    if runtime is None:
        if caps.tx_quiet_ms:
            print(f"Quiet interval  {duration(caps.tx_quiet_ms)}")
        return

    print(f"TX gate  {'Armed' if runtime.armed else 'Closed'}")
    if runtime.fault:
        print("Timing  Firmware timing fault")
    elif runtime.quarantine:
        print(f"Timing  Startup quarantine, {duration(runtime.retry_ms)} remaining")
    elif runtime.retry_ms:
        print(f"Timing  Deferred, check again in {duration(runtime.retry_ms)}")
    else:
        print("Timing  No delay reported")
    print(f"Airtime  {duration(runtime.used_ms)} charged, "
          f"{duration(runtime.remaining_ms)} of budget remaining")
    if not args.arm:
        length = caps.max_tx if args.length is None else args.length
        print(f"Packet estimate  {duration(runtime.estimated_ms)} for {length} bytes")


def wait_for_tx(args, retry_ms, *, quarantine=False):
    if not args.json:
        reason = "Startup quarantine" if quarantine else "Firmware deferred TX"
        print(f"{reason}. Checking again in {duration(retry_ms)}.", file=sys.stderr, flush=True)
    time.sleep(retry_ms / 1000)
