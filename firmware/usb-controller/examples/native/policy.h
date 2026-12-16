// SPDX-License-Identifier: GPL-2.0-only
#pragma once
/* The virtual sink has no RF output. Exercise rejection and accounting. */
static unsigned attempts;
static bool blocked;
#define policy_init() (attempts = 0)
#define policy_admit(length) (blocked ? CTL_REPLY_POLICY : CTL_REPLY_OK)
#define policy_finish(length, sent) (++attempts)
