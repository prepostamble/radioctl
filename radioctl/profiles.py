"""Portable network profiles. JSON integers use canonical units."""

from dataclasses import dataclass
from pathlib import Path
from collections.abc import Mapping
import json

from .abi import Metadata, Op
from .capabilities import Configuration, ConfigurationError
from .configuration import named_configuration, resolve_configuration, resolve_fields
from .registry import operation_name

MAX_PROFILE = 64 * 1024


def unique_table(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ConfigurationError("invalid_profile", f"Duplicate profile key {key!r}")
        result[key] = value
    return result


def reject_noninteger(value):
    raise ConfigurationError("invalid_profile", "Use JSON integers or quote quantities with units",
                             requested=value)


@dataclass(frozen=True)
class Profile:
    name: str
    modulation: str
    parameters: Mapping
    description: str
    requirements: Mapping
    operations: Mapping

    @classmethod
    def load(cls, path):
        with Path(path).open("rb") as source:
            raw = source.read(MAX_PROFILE + 1)
        if len(raw) > MAX_PROFILE:
            raise ConfigurationError("invalid_profile", "Profile exceeds 64 KiB")
        try:
            return cls.parse(json.loads(raw.decode("utf-8"), object_pairs_hook=unique_table,
                                        parse_float=reject_noninteger, parse_constant=reject_noninteger))
        except ConfigurationError:
            raise
        except ValueError as error:
            raise ConfigurationError("invalid_profile", f"Invalid JSON profile: {error}") from error

    @classmethod
    def parse(cls, doc):
        allowed = {"schema", "name", "description", "modulation", "parameters", "requires", "operations"}
        if not isinstance(doc, dict) or type(doc.get("schema")) is not int or doc["schema"] != 1:
            raise ConfigurationError("invalid_profile", "A portable profile requires schema 1")
        if unknown := doc.keys() - allowed:
            raise ConfigurationError("invalid_profile", f"Unknown profile keys: {sorted(unknown)}")
        if not all(isinstance(doc.get(key), str) and doc[key].isprintable() for key in ("name", "modulation")):
            raise ConfigurationError("invalid_profile", "A profile needs a name and modulation")
        requirements = doc.get("requires", {})
        operations = doc.get("operations", {})
        if not all(isinstance(part, dict) for part in (doc.get("parameters"), requirements, operations)):
            raise ConfigurationError("invalid_profile", "Parameters, operations, and requirements must be tables")
        if requirements.keys() - {"operations", "metadata", "device", "minimum_abi_minor", "extensions"}:
            raise ConfigurationError("invalid_profile", "Unknown capability requirement in profile")
        description = doc.get("description", "")
        if not isinstance(description, str):
            raise ConfigurationError("invalid_profile", "Profile description must be text")
        return cls(doc["name"], doc["modulation"], doc["parameters"], description, requirements, operations)


@dataclass(frozen=True)
class ValidatedProfile:
    configuration: Configuration
    operations: Mapping[int, Mapping[int, int]]
    current_unavailable: tuple[str, ...]


def checked_list(value, name):
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigurationError("invalid_profile", f"{name} requires an array of names")
    return value


def operation_names(caps):
    names = {}
    for op in caps.operations:
        mapping = (caps.vendor_operations or {}).get(op)
        name = f"x-{mapping[0].hex}.operation-{mapping[1]}" if mapping else operation_name(op)
        names[name] = op
    return names


def validate_profile(profile, radio, *, status=None):
    caps = radio.capabilities
    reqs = profile.requirements
    if "device" in reqs and reqs["device"] != radio.session.identity:
        raise ConfigurationError("incompatible_profile", f"Profile requires device {reqs['device']!r}",
                                 requested=reqs["device"], actual=radio.session.identity)
    minor = reqs.get("minimum_abi_minor", 0)
    if type(minor) is not int or not 0 <= minor <= 255:
        raise ConfigurationError("invalid_profile", "minimum_abi_minor must be an integer from 0 to 255")
    if radio.session.version[1] < minor:
        raise ConfigurationError("abi_incompatible", f"Profile requires ABI minor {minor} or newer")
    available = operation_names(caps)
    named_ops = set(checked_list(reqs.get("operations", []), "operations")) | profile.operations.keys()
    if absent := named_ops - available.keys():
        raise ConfigurationError("unsupported_operation", f"Profile requires unsupported operations: {sorted(absent)}",
                                 permitted=list(available), operations=sorted(absent))
    missing_meta = set(checked_list(reqs.get("metadata", []), "metadata")) - {
        Metadata(key).name.lower().replace("_", "-") if key in Metadata._value2member_map_ else f"metadata-{key}"
        for key in caps.metadata
    }
    if missing_meta:
        raise ConfigurationError("incompatible_profile", f"Profile requires unsupported metadata: {sorted(missing_meta)}")
    extensions = {f"{vendor}:{local}" for vendor, local, _ in caps.vendor_extensions}
    if missing_ext := set(checked_list(reqs.get("extensions", []), "extensions")) - extensions:
        raise ConfigurationError("incompatible_profile", f"Profile requires unsupported extensions: {sorted(missing_ext)}")
    config = resolve_configuration(caps, profile.parameters, profile.modulation)
    if "tx" in named_ops and caps.tx_fixed is not None and config != caps.tx_fixed:
        raise ConfigurationError("firmware_policy", "Profile requires TX but differs from the manufacturer-enforced PHY",
                                 permitted=named_configuration(caps, caps.tx_fixed))
    for name in sorted(named_ops):
        caps.encode_configuration(config, available[name])
    preferences = {available[name]: resolve_fields(caps.operations[available[name]], settings, 1, available[name])
                   for name, settings in profile.operations.items()}
    unavailable = set(status.unavailable_operations if status is not None else ())
    if status is not None and status.state.name in ("DISABLED", "FAULT"):
        unavailable.update((Op.RX, Op.ACQUIRE, Op.TX))
    return ValidatedProfile(config, preferences, tuple(sorted(name for name in named_ops if available[name] in unavailable)))


def export_profile(caps, configuration):
    result = named_configuration(caps, configuration)
    frequency = result["parameters"].get("frequency")
    if frequency is not None and frequency > (1 << 53) - 1:
        result["parameters"]["frequency"] = f"{frequency} Hz"
    return {"schema": 1, "name": "radio-configuration", **result}
