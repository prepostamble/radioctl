"""ROM descriptors for the USB controller firmware."""

from radioctl.abi import Metadata, Observation, Op
from radioctl.capabilities import Configuration, Field, make_descriptor
from radioctl.tx_policy import AirtimePolicy

LORA = 1
CONTROLLER_IDENTITY = "USB Controller"
CONTROLLER_433_IDENTITY = "USB Controller 433"
CONTROLLER_433_PHYSICAL = (410000000, 493000000)
CONTROLLER_433_RX = (430000000, 440000000)
CONTROLLER_433_IMAGE = (0x6b, 0x6f)
TX_PHY = Configuration(LORA, {1: 868100000, 2: 125000, 3: 7, 4: 5, 5: 18, 6: 8})
UK_TX_PHY = Configuration(LORA, {**TX_PHY.fields, 1: 869525000})
UK_TX_MAX = 255
UK_TX_POLICY = AirtimePolicy("uk-869-10pct", 869400000, 869650000, 100, 3600000, 3961012, 10, 65)
CONTROLLER_433_DEFAULT = Configuration(LORA, {**TX_PHY.fields, 1: 433920000})
PHY = (Field(1, (850000000, 930000000), True), Field(2, (62500, 125000, 250000, 500000)),
       Field(3, (7, 12), True), Field(4, (5, 8), True), Field(5, (0, 255), True),
       Field(6, (1, 65535), True))
ACQUISITION = (Field(1, (1, 60000), True), Field(2, (1, 2, 4, 8, 16)),
               Field(3, (0, 255), True), Field(4, (0, 255), True))
CONTROLLER_METADATA = (
    Metadata.TICK_US, Metadata.RSSI_HALF_DBM, Metadata.SNR_QUARTER_DB, Metadata.CONFIG_ID,
    Metadata.CRC_OK, Metadata.ENABLE_PIN, Metadata.DEVICE_ERRORS, Metadata.DEVICE_DETAIL,
    Metadata.RECOVERIES, Metadata.SIGNAL_RSSI_HALF_DBM, Metadata.SWITCH_US, Metadata.CAD_US,
    Metadata.RX_READY_US, Metadata.OCCUPIED_US, Metadata.DROPPED_PACKETS,
    Metadata.COALESCED_OBSERVATIONS,
)


def descriptor(variant="uk-869", *, modern=False):
    operations = {op: ACQUISITION if op == Op.ACQUIRE else ()
                  for op in (Op.CONFIGURE, Op.RX, Op.ACQUIRE, Op.TX, Op.CANCEL, Op.STATUS, Op.RSSI, Op.READ_CONFIG)}
    if variant == "rx-433":
        del operations[Op.TX]
        return make_descriptor("Controller 433", 255, 0,
                               {LORA: (Field(1, CONTROLLER_433_RX, True), *PHY[1:])}, operations,
                               CONTROLLER_METADATA, sum(Observation), defaults=(CONTROLLER_433_DEFAULT,),
                               max_request=42, physical_families={LORA: (Field(1, CONTROLLER_433_PHYSICAL, True),)})
    if variant == "uk-869":
        operations[Op.TX_POLICY] = ()
        return make_descriptor("Controller", 255, UK_TX_MAX, {LORA: PHY}, operations, CONTROLLER_METADATA,
                               sum(Observation), UK_TX_PHY, (0, 0), tx_requires_rx=True,
                               defaults=(UK_TX_PHY,), max_request=UK_TX_MAX, upgrade_minor=None if modern else 2,
                               minor=2 if modern else 1, confirmation=7 if modern else None,
                               tx_airtime=UK_TX_POLICY)
    if variant != "legacy-868":
        raise ValueError(f"Unknown controller descriptor variant {variant}")
    return make_descriptor("Controller", 255, 32, {LORA: PHY}, operations, CONTROLLER_METADATA,
                           sum(Observation), TX_PHY, (40000, 0), tx_requires_rx=True,
                           defaults=(TX_PHY,), max_request=42)
