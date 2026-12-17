// SPDX-License-Identifier: GPL-2.0-only
#include "tx_policy.h"
#ifdef CONTROLLER_UK_TX
#include "airtime.h"
FW_PARAM uint16_t tx_rf_ms;
#define policy_begin_measurement() (tx_rf_ms = 0)

/* A failed attempt keeps the reservation. Bound successful charges using
 * the slow-clock allowance as well as the nominal PHY estimate. */
static uint8_t policy_settle(uint8_t length, bool sent)
{
    if (tx_rf_ms >= TX_FAULT_MS)
        return 0;
    if (sent) {
        uint8_t envelope = (uint8_t)((tx_rf_ms + 11U) >> 3);
        uint8_t nominal = tx_policy_estimate(length);
        return envelope > nominal ? envelope : nominal;
    }
    return TX_RESERVE_UNITS;
}
#include "rolling.h"
#endif
