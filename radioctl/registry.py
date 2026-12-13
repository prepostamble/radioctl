"""Standard ABI names and units. Device descriptors supply constraints."""

from dataclasses import dataclass

from .abi import Op


@dataclass(frozen=True)
class Description:
    name: str
    unit: str
    purpose: str


FAMILIES = {1: "lora", 2: "fsk"}
COMMON = {
    1: Description("frequency", "Hz", "RF centre frequency"),
    22: Description("tx-power", "dBm", "Requested transmitter output power"),
    23: Description("channel", "", "Hardware channel identifier"),
    24: Description("channel-plan", "", "Manufacturer channel plan selector"),
    25: Description("packet-format", "", "Hardware packet format selector"),
}
PHY = {
    1: {
        2: Description("bandwidth", "Hz", "Occupied LoRa channel bandwidth"),
        3: Description("spreading-factor", "", "LoRa spreading factor"),
        4: Description("coding-rate-denominator", "", "Denominator N in LoRa coding rate 4/N"),
        5: Description("sync-word", "", "Logical LoRa sync byte"),
        6: Description("preamble", "symbols", "LoRa preamble length"),
    },
    2: {
        20: Description("bit-rate", "bit/s", "Gross FSK bit rate"),
        21: Description("deviation", "Hz", "Peak FSK frequency deviation"),
    },
}
ARGUMENTS = {
    Op.ACQUIRE: {
        1: Description("acquisition-window", "ms", "Initial time allowed to acquire a packet"),
        2: Description("cad-symbols", "symbols", "LoRa symbols sampled by the channel activity detector"),
        3: Description("cad-peak", "", "Peak threshold for channel activity detection"),
        4: Description("cad-minimum", "", "Minimum threshold for channel activity detection"),
    },
}
UNITS = {0: "", 1: "Hz", 2: "dBm", 3: "ms", 4: "symbols", 5: "bit/s", 6: "us", 7: "ppm"}
FEATURES = {1: "parameter-schema", 2: "configuration-readback", 3: "resource-groups"}


def describe(scope, owner, field):
    if field.vendor is not None:
        unit = UNITS[field.unit or 0]
        return Description(f"x-{field.vendor.hex}.{field.key}", unit, field.help)
    if scope == 0:
        known = COMMON.get(field.id) or PHY.get(owner, {}).get(field.id)
    else:
        known = ARGUMENTS.get(owner, {}).get(field.id)
    if known is None:
        known = Description(f"parameter-{field.id}", "", "Device-declared parameter")
    if field.unit is not None:
        return Description(known.name, UNITS[field.unit], known.purpose)
    return known


def family_name(family):
    return FAMILIES.get(family, f"family-{family}")


def operation_name(code):
    return Op(code).name.lower().replace("_", "-") if code in Op._value2member_map_ else f"operation-{code}"
