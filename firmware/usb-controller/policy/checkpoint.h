// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <stdbool.h>
#include <stdint.h>

/* Optional conservative alternative for targets with trusted continuous time.
 * Providers must authenticate format, policy, device and freshness, and
 * reject rollback. Never synthesize an empty record after a failed read.
 * Charge the entire reserve durably BEFORE permitting the hardware start.
 * Expire all debt together one window after the latest possible RF end. */
struct checkpoint {
    uint64_t written_ms;
    uint64_t expires_ms;
    uint32_t debt;
};

struct checkpoint_gate {
    struct checkpoint record;
    uint64_t last_ms;
    bool valid;
    bool pending;
};

static bool checkpoint_open(struct checkpoint_gate *gate)
{
    struct checkpoint record;
    uint64_t now;
    gate->valid = false;
    if (!ledger_load(&record) || !clock_read(&now) || now < record.written_ms ||
        record.debt > LEDGER_LIMIT ||
        (record.debt && (record.expires_ms < record.written_ms ||
         record.expires_ms - record.written_ms != LEDGER_RETENTION_MS)))
        return false;
    gate->record = record;
    gate->last_ms = now;
    gate->pending = false;
    gate->valid = true;
    return true;
}

/* A provider must diagnose stalled/invalid clocks, not just decreasing values. */
static bool checkpoint_healthy(struct checkpoint_gate *gate)
{
    uint64_t now;
    if (!gate->valid || !clock_read(&now) || now < gate->last_ms ||
        (gate->pending && now >= gate->record.expires_ms)) {
        gate->valid = false;
        return false;
    }
    gate->last_ms = now;
    return true;
}

static bool checkpoint_reserve(struct checkpoint_gate *gate, uint32_t units)
{
    if (gate->pending || !units || units > LEDGER_LIMIT || !checkpoint_healthy(gate))
        return false;
    uint64_t now = gate->last_ms;
    if (now > UINT64_MAX - LEDGER_RETENTION_MS) {
        gate->valid = false;
        return false;
    }
    uint32_t debt = now >= gate->record.expires_ms ? 0 : gate->record.debt;
    if (debt > LEDGER_LIMIT - units)
        return false;
    struct checkpoint next = {now, now + LEDGER_RETENTION_MS, debt + units};
    if (!ledger_store(&next)) {
        gate->valid = false;
        return false;
    }
    gate->record = next;
    gate->pending = true;
    return true;
}

static void checkpoint_finish(struct checkpoint_gate *gate)
{
    gate->pending = false; /* No refund, including on reset, fault or disconnect. */
}
