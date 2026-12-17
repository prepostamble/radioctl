// SPDX-License-Identifier: GPL-2.0-only
#include "tx_policy.h"
#ifdef CONTROLLER_UK_TX
#include "airtime.h"
FW_PARAM uint16_t tx_rf_ms;
#define policy_begin_measurement() (tx_rf_ms = 0)

/* A failed attempt keeps the reservation. Bound successful charges using
 * the slow-clock allowance as well as the nominal PHY estimate. */
#define policy_measurement_invalid() (tx_rf_ms >= TX_FAULT_MS)
static uint8_t policy_charge(uint8_t length)
{
    uint8_t envelope = (uint8_t)((tx_rf_ms + 11U) >> 3);
    uint8_t nominal = tx_policy_estimate(length);
    return envelope > nominal ? envelope : nominal;
}
#include "rolling.h"
#elif defined(CONTROLLER_TX)
FW_BIT legacy_reserved;
#endif
