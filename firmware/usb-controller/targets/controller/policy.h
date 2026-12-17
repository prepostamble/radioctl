// SPDX-License-Identifier: GPL-2.0-only
#pragma once
/* This target selects one of two admission policies at build time.
 * A successful admission MUST be finished, even on uncertain RF failure. */
#if CTL_HAS_TX_POLICY
#include "tx_policy.h"
#if !defined(CONTROLLER_UK_TX) || CTL_TX_HZ != 869525000UL || \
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
extern FW_BIT legacy_reserved;
static FW_PARAM uint32_t quiet_since;
#define policy_init() do { legacy_reserved = false; quiet_since = platform_ms(); } while (0)
static uint8_t legacy_admit(void)
{
    if (legacy_reserved || (uint32_t)(platform_ms() - quiet_since) < CTL_TX_QUIET_MS)
        return CTL_REPLY_WAIT;
    legacy_reserved = true;
    return CTL_REPLY_OK;
}
#define policy_admit(length) legacy_admit()
#define policy_finish(length, sent) policy_init()
#endif
