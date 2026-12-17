// SPDX-License-Identifier: GPL-2.0-only
#pragma once
/* The controller opens the common domain once, never on backend recovery. */
#define policy_init() ((void)0)
#define policy_healthy() budget_ok()
#define policy_admit(n) (budget_charge(airtime_ms(n)) ? CTL_REPLY_OK : CTL_REPLY_POLICY)
#define policy_finish(n, sent) budget_settle()
