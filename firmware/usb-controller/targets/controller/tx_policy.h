// SPDX-License-Identifier: GPL-2.0-only
#ifndef CONTROLLER_TX_POLICY_H
#define CONTROLLER_TX_POLICY_H

#include "platform.h"
#include <stdbool.h>
#include <stdint.h>

/* 12 full buckets exceed one real hour even at +10% clock error. */
#define TX_BUCKET_MS 330001UL
#define TX_BUCKET_COUNT 13
#define TX_QUARANTINE_MS (12UL * TX_BUCKET_MS + 1000UL)
#define TX_MIN_OFF_MS 8U
#define TX_UNIT_MS 10
#define TX_LIMIT_UNITS 36000U
#define TX_RESERVE_UNITS 65U
#define TX_HOST_TIMEOUT_MS 500U
#define TX_FAULT_MS (TX_HOST_TIMEOUT_MS + 10U)
/* 8 measured ms per 10 ms charged, including quantisation allowance. */
#if ((TX_FAULT_MS - 1UL + 11UL) / 8UL) > TX_RESERVE_UNITS || TX_RESERVE_UNITS > 255
#error UK reservation does not bound the measured-time envelope
#endif
#define TX_FLAG_ARMED 1
#define TX_FLAG_QUARANTINE 2
#define TX_FLAG_TIMING_FAULT 4

void tx_policy_init(uint32_t now);
void tx_policy_arm(void);
uint8_t tx_policy_flags(void);
uint32_t tx_policy_wait(uint32_t now);
uint16_t tx_policy_used(void);
uint8_t tx_policy_estimate(uint8_t length);
/* Zero reserves airtime. A positive result is the retry delay unless closed. */
#define TX_POLICY_CLOSED UINT32_MAX
uint32_t tx_policy_admit(uint32_t now);
bool tx_policy_pending(void);
void tx_policy_finish(uint32_t now, uint8_t length, bool sent);

/* RF switch-on time measured by the radio HAL path, saturated at UINT16_MAX. */
extern FW_PARAM uint16_t tx_rf_ms;

#endif
