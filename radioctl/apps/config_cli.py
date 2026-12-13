"""Schema-generated configuration commands on the public radioctl API."""

import json

from radioctl import ConfigurationSnapshot, Op
from radioctl.capabilities import ConfigurationError
from radioctl.configuration import (display_value, named_configuration, parameter_rows, resolve_configuration,
                                    select_family)
from radioctl.profiles import Profile, export_profile, operation_names, validate_profile
from radioctl.extensions12 import policy_rows
from radioctl.registry import family_name


def add_commands(commands, add_device):
    config = commands.add_parser("config", help="inspect, validate, and apply named configurations")
    actions = config.add_subparsers(dest="action", required=True)
    help_text = {
        "show": "read committed and effective configurations",
        "explain": "show discovered parameters, defaults, and constraints",
        "get": "read a named parameter",
        "validate": "validate a portable profile without changing radio state",
        "diff": "compare a portable profile to the committed configuration",
        "apply": "apply a profile and confirm the hardware configuration",
        "export": "write the committed configuration as a portable JSON profile",
        "set": "change named values, for example frequency=\"868 MHz\"",
        "edit": "interactively edit values from the discovered schema",
    }
    for action, help_line in help_text.items():
        parser = actions.add_parser(action, help=help_line)
        add_device(parser)
        parser.add_argument("--json", action="store_true", help="write structured output and error codes")
        if action in ("validate", "diff", "apply"):
            parser.add_argument("--profile", required=True, help="portable JSON profile")
        if action in ("explain", "set", "edit"):
            parser.add_argument("--modulation", help="modulation name from the descriptor")
        if action in ("set", "apply", "edit"):
            parser.add_argument("--dry-run", action="store_true", help="validate and show changes without applying")
        if action == "get":
            parser.add_argument("parameter")
        if action == "set":
            parser.add_argument("assignments", nargs="+", metavar="NAME=VALUE")


def emit(args, data, lines=()):
    if args.json or args.action == "export":
        print(json.dumps(data, indent=2))
    else:
        for line in lines:
            print(line)


def snapshot(caps, entry):
    if entry is None:
        return None
    return {"id": entry.identifier, **named_configuration(caps, entry.configuration)}


def explain(caps, families, current=None):
    groups, lines = {}, []
    for family in families:
        name = family_name(family)
        fields = current.fields if current is not None and current.family == family else None
        rows = parameter_rows(caps.families[family], 0, family, fields)
        groups[name] = rows
        lines.append(f"{name}")
        for row in rows:
            unit = row["unit"]
            if row["range"] is not None:
                permitted = " to ".join(display_value(value, unit) for value in row["range"])
            else:
                permitted = ", ".join(display_value(value, unit) for value in row["values"])
            detail = f"{row['type']}, {permitted}"
            if row["step"]:
                detail += f", step {display_value(row['step'], unit)}"
            if row["default"] is not None:
                detail += f", default {display_value(row['default'], unit)}"
            if row["current"] is not None:
                detail += f", current {display_value(row['current'], unit)}"
            if row["read_only"]:
                detail += ", read-only"
            if row["requires"]:
                dependency = row["requires"]
                detail += f", available when {dependency['parameter']}={dependency['equals']}"
            lines.append(f"  {row['name']}   {row['purpose']} ({detail})")
    return groups, lines


def get_assignments(arguments):
    values = {}
    for assignment in arguments:
        key, delimiter, value = assignment.partition("=")
        if not delimiter or not key or key in values:
            raise ConfigurationError("invalid_assignment", f"Supply each parameter once as NAME=VALUE: {assignment!r}")
        values[key] = value
    return values


def configuration_diff(before, after):
    changes = {}
    baseline = before or {"modulation": None, "parameters": {}}
    if baseline["modulation"] != after["modulation"]:
        changes["modulation"] = {"from": baseline["modulation"], "to": after["modulation"]}
    keys = baseline["parameters"].keys() | after["parameters"].keys()
    for name in sorted(keys):
        old = baseline["parameters"].get(name)
        new = after["parameters"].get(name)
        if old != new:
            changes[name] = {"from": old, "to": new}
    return changes


def run_config(args, radio):
    caps = radio.capabilities
    state = radio.status()
    readback = caps.supports_readback()
    effective_readback = caps.supports_readback(effective=True)
    committed = radio.read_configuration() if readback else None
    effective = radio.read_configuration(effective=True) if effective_readback else None
    base = committed.configuration if committed else caps.immutable
    staged = snapshot(caps, committed)
    active = snapshot(caps, effective)
    status_line = f"Radio state: {state.state.name}"
    level = "effective" if active else "committed" if staged else "descriptor" if caps.immutable else "unavailable"
    unavailable = [name for name, op in operation_names(caps).items() if op in state.unavailable_operations]
    data = {"state": state.state.name, "readback_available": readback, "committed": staged, "effective": active,
            "confirmation": level, "effective_readback_available": effective_readback,
            "unavailable_operations": unavailable}
    if args.action == "show":
        lines = [status_line]
        for label, value in (("Committed", staged), ("Effective", active)):
            if value is None:
                available = effective_readback if label == "Effective" else readback
                lines.append(f"{label}: {'none' if available else 'device does not advertise this view'}")
            else:
                lines.append(f"{label}: {value['modulation']}, ID {value['id']}")
                rows = explain(caps, (select_family(caps, value["modulation"]),),
                               committed.configuration if label == "Committed" else effective.configuration)[0]
                for row in rows[value["modulation"]]:
                    lines.append(f"  {row['name']} = {display_value(row['current'], row['unit'])}")
        emit(args, data, lines)
        return
    if args.action == "explain":
        families = (select_family(caps, args.modulation),) if args.modulation else caps.families
        groups, lines = explain(caps, families, effective.configuration if effective else base)
        ops = {name: parameter_rows(caps.operations[code], 1, code) for name, code in operation_names(caps).items()}
        policy = policy_rows(caps)
        op_lines = []
        if caps.minor == 2:
            views = [name for name, available in (("committed", readback), ("effective", effective_readback)) if available]
            op_lines.append("Readback  " + (", ".join(views) if views else "unavailable"))
        for name, fields in ops.items():
            if not fields:
                continue
            op_lines.append(f"Operation {name}")
            for row in fields:
                values = row["range"] if row["range"] is not None else row["values"]
                allowed = " to " if row["range"] is not None else ", "
                default = (f", default {display_value(row['default'], row['unit'])}"
                           if row["default"] is not None else "")
                op_lines.append(f"  {row['name']}   {row['purpose']} "
                                f"({allowed.join(display_value(value, row['unit']) for value in values)}{default})")
        for plan in policy["channel_plans"]:
            channels = ", ".join(f"{number} = {display_value(hz, 'Hz')}" for number, hz in plan["channels_hz"].items())
            op_lines.append(f"Channel plan {plan['name']} (selector {plan['selector']})  {channels}")
        for fmt in policy["packet_formats"]:
            op_lines.append(f"{fmt['operation'].upper()} format {fmt['name']}  "
                            f"{fmt['interface_max']} bytes at the radioctl interface")
        for rule in policy["constraints"]:
            condition = ", ".join(f"{key}={value}" for key, value in rule["when"].items())
            ranges = ", ".join(str(low) if low == high else f"{low}–{high}" for low, high in rule["permitted"])
            op_lines.append(f"{rule['operation'].upper()} {rule['parameter']} permits {ranges}"
                            + (f" when {condition}" if condition else ""))
        emit(args, {**data, "modulations": groups, "operations": ops, **policy}, [status_line, *lines, *op_lines])
        return
    if args.action in ("get", "export"):
        source = committed if args.action == "export" else effective or committed
        if source is None and caps.immutable is not None:
            source = ConfigurationSnapshot(None, caps.immutable)
        if source is None:
            raise ConfigurationError("configuration_unavailable", "No readable configuration. Use config explain "
                                     "to discover settings, or use firmware with readback support.")
        if args.action == "export":
            emit(args, export_profile(caps, source.configuration))
            return
        rows = parameter_rows(caps.families[source.configuration.family], 0, source.configuration.family,
                              source.configuration.fields)
        options = {row["name"]: row for row in rows}
        if args.parameter not in options:
            raise ConfigurationError("unsupported_parameter", f"Unknown parameter {args.parameter!r}",
                                     parameter=args.parameter, permitted=list(options))
        row = options[args.parameter]
        origin = level
        emit(args, {"name": row["name"], "value": row["current"], "unit": row["unit"], "source": origin},
             [f"{row['name']} = {display_value(row['current'], row['unit'])} ({origin})"])
        return
    if args.action in ("validate", "diff", "apply"):
        validated = validate_profile(Profile.load(args.profile), radio, status=state)
        candidate = validated.configuration
        data["current_unavailable"] = validated.current_unavailable
        data["operation_preferences"] = {
            name: {row["name"]: row["current"] for row in
                   parameter_rows(caps.operations[code], 1, code, validated.operations[code])}
            for name, code in operation_names(caps).items() if code in validated.operations}
    else:
        family = select_family(caps, args.modulation, base)
        if args.action == "set":
            values = get_assignments(args.assignments)
        else:
            import sys
            if not sys.stdin.isatty():
                raise ConfigurationError("interactive_required", "Use config set for non-interactive input")
            values = interactive(caps, family, base)
        candidate = resolve_configuration(caps, values, family, base)
    requested = named_configuration(caps, candidate)
    changes = configuration_diff(staged or named_configuration(caps, caps.immutable), requested)
    data.update({"valid": True, "changes": changes, "requested": requested, "validation_scope": "descriptor"})
    lines = ["Configuration passes advertised constraints. Device acceptance requires confirmation."]
    if data.get("current_unavailable"):
        lines.append("Currently unavailable: " + ", ".join(data["current_unavailable"]))
    if data.get("operation_preferences"):
        lines.append("Operation preferences validated. Select the operation separately to use them.")
    units = {row["name"]: row["unit"] for row in parameter_rows(caps.families[candidate.family], 0, candidate.family)}
    lines.extend(f"  {key}: {display_value(change['from'], units.get(key, ''))} -> "
                 f"{display_value(change['to'], units.get(key, ''))}" for key, change in changes.items())
    if args.action in ("validate", "diff") or args.dry_run:
        emit(args, data, lines)
        return
    if not effective_readback:
        raise ConfigurationError("readback_unsupported", "This firmware cannot confirm configuration application. "
                                 "Use config validate or upgrade to a device with configuration readback.")
    if data.get("current_unavailable"):
        raise ConfigurationError("unavailable_operation", "The profile requires an operation currently unavailable",
                                 operations=data["current_unavailable"])
    rx_arguments = validated.operations.get(Op.RX) if args.action == "apply" else None
    confirmed = radio.apply_configuration(candidate, rx_arguments=rx_arguments)
    committed = radio.read_configuration()
    emit(args, {**data, "committed": snapshot(caps, committed), "verified": snapshot(caps, confirmed),
                "confirmation": "effective"},
         [*lines, f"Applied and verified configuration {confirmed.identifier}."])


def interactive(caps, family, base):
    current = base.fields if base is not None and base.family == family else None
    values = {}
    for row in parameter_rows(caps.families[family], 0, family, current):
        if row["read_only"]:
            continue
        default = row["current"] if row["current"] is not None else row["default"]
        hint = display_value(default, row["unit"])
        response = input(f"{row['name']} ({row['purpose']}) [{hint}]: ").strip()
        if response:
            values[row["name"]] = response
    return values
