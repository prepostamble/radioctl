// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#if CTL_HAS_TX_POLICY
#include "tx_policy.h"
#define tx_authorized() tx_policy_pending()
#define tx_measure(elapsed) (tx_rf_ms = (elapsed) < UINT16_MAX ? (uint16_t)(elapsed) : UINT16_MAX)
/* 255 bytes at the fixed PHY take 399.616 ms before ramp margin. */
#define TX_RADIO_TIMEOUT_MS 450UL
#else
extern FW_BIT legacy_reserved;
#define tx_authorized() legacy_reserved
#define TX_RADIO_TIMEOUT_MS 200UL
#define TX_HOST_TIMEOUT_MS 300UL
/* Count whole bursts that could overlap either end of a rolling hour. */
#if ((3600000UL + TX_HOST_TIMEOUT_MS) / CTL_TX_QUIET_MS + 1) * TX_HOST_TIMEOUT_MS > 36000UL
#error TX timing exceeds the UK 1 percent duty cycle budget
#endif
#endif
