// SPDX-License-Identifier: GPL-2.0-only
#pragma once
/* Simulated controller storage. Only test stimuli can change its clock.
 * Deliberately share the budget across all instances. */
#define POLICY_INSTANCED
struct checkpoint;
static bool ledger_load(struct checkpoint *);
static bool ledger_store(const struct checkpoint *);
static bool clock_read(uint64_t *);
#define LEDGER_LIMIT 4U
#define LEDGER_RETENTION_MS (60000ULL + FW_DEFERRED_TX)
#include "checkpoint.h"

static struct checkpoint disk;
static struct checkpoint_gate gate;
static uint64_t rtc;
static bool invalid_clock, corrupt, write_failed;
static unsigned settlements, successes;

static bool clock_read(uint64_t *out)
{
    *out = rtc;
    return !invalid_clock;
}

static bool ledger_load(struct checkpoint *record)
{
    *record = disk;
    return !corrupt;
}

static bool ledger_store(const struct checkpoint *next)
{
    if (write_failed)
        return false;
    disk = *next;
    return true;
}

#define policy_init() do { if (!fw_index) (void)checkpoint_open(&gate); } while (0)
#define policy_healthy() checkpoint_healthy(&gate)
#define policy_admit(n) (checkpoint_reserve(&gate, 1) ? CTL_REPLY_OK : CTL_REPLY_POLICY)
static void policy_finish(request_size_t size, bool sent)
{
    assert(gate.pending && size && size <= CTL_MAX_TX);
    ++settlements;
    successes += sent;
    checkpoint_finish(&gate);
}
