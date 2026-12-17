// SPDX-License-Identifier: GPL-2.0-only
#pragma once
/* This target selects one of two admission policies at build time.
 * A successful admission MUST be finished, even on uncertain RF failure. */
#if CTL_HAS_TX_POLICY
#include "tx_policy.h"
#if !defined(CONTROLLER_UK_TX) || CTL_TX_HZ != RADIO_TX_FREQUENCY_HZ || \
    CTL_TX_BOOT_MS != TX_QUARANTINE_MS || CTL_TX_LIMIT_UNITS != TX_LIMIT_UNITS || CTL_TX_RESERVE_UNITS != TX_RESERVE_UNITS
#error UK firmware and descriptor must agree on the enforced TX policy
#endif
#define policy_init() tx_policy_init(platform_ms())
#define policy_admit(length) tx_policy_admit(platform_ms())
#define policy_finish(length, sent) tx_policy_finish(platform_ms(), length, sent)
#define policy_closed TX_POLICY_CLOSED
#define policy_arm tx_policy_arm
#define policy_flags tx_policy_flags
#define policy_wait() tx_policy_wait(platform_ms())
#define policy_used tx_policy_used
#define policy_estimate tx_policy_estimate
#else
#ifdef CONTROLLER_UK_TX
#error UK transmitter requires the rolling ledger
#endif
static FW_PARAM uint32_t quiet_since;
#define policy_init() (quiet_since = platform_ms())
#define policy_admit(length) ((uint32_t)(platform_ms() - quiet_since) < RADIO_TX_QUIET_MS ? CTL_REPLY_WAIT : CTL_REPLY_OK)
#define policy_finish(length, sent) policy_init()
#endif
