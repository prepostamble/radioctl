// SPDX-License-Identifier: GPL-2.0-only
#pragma once
/* Integer units and controller ticks only. The target supplies the window
 * geometry, bounds and the charge for the reserved attempt. */
static FW_STORAGE uint16_t buckets[TX_BUCKET_COUNT];
static FW_PARAM uint32_t epoch;
static FW_PARAM uint16_t used, last_end;
static FW_PARAM uint8_t slot;
static FW_PARAM uint8_t flags;
static FW_BIT pending, off_pending;

void tx_policy_init(uint32_t now)
{
    uint8_t i;
    for (i = 0; i < TX_BUCKET_COUNT; ++i)
        buckets[i] = 0;
    epoch = now;
    slot = 0;
    used = 0;
    pending = off_pending = false;
    flags = TX_FLAG_QUARANTINE;
}

void tx_policy_arm(void)
{
    flags |= TX_FLAG_ARMED;
}

uint8_t tx_policy_flags(void)
{
    return flags;
}

uint32_t tx_policy_wait(uint32_t now)
{
    uint32_t elapsed = now - epoch;
    if (flags & TX_FLAG_QUARANTINE) {
        if (elapsed < TX_QUARANTINE_MS)
            return TX_QUARANTINE_MS - elapsed;
        flags &= ~TX_FLAG_QUARANTINE;
    }
    if (off_pending) {
        /* Low-word wrap can add one short defer after a long idle. It
         * cannot shorten the off interval. The flag clears on eligibility. */
        uint16_t off = (uint16_t)((uint16_t)now - last_end);
        if (off < TX_MIN_OFF_MS)
            return TX_MIN_OFF_MS - off;
        off_pending = false;
    }
    while (used && elapsed >= TX_BUCKET_MS) {
        elapsed -= TX_BUCKET_MS;
        epoch += TX_BUCKET_MS;
        if (++slot == TX_BUCKET_COUNT)
            slot = 0;
        used -= buckets[slot];
        buckets[slot] = 0;
    }
    if (!used) {
        epoch = now;
        return 0;
    }
    return used > TX_LIMIT_UNITS - TX_RESERVE_UNITS ? TX_BUCKET_MS - elapsed : 0;
}

uint16_t tx_policy_used(void)
{
    return used + (pending ? TX_RESERVE_UNITS : 0);
}

uint32_t tx_policy_admit(uint32_t now)
{
    uint32_t wait;

    if ((flags & (TX_FLAG_ARMED | TX_FLAG_TIMING_FAULT)) != TX_FLAG_ARMED || pending)
        return TX_POLICY_CLOSED;
    wait = tx_policy_wait(now);
    if (!wait) {
        pending = true;
        policy_begin_measurement();
    }
    return wait;
}

bool tx_policy_pending(void)
{
    return pending;
}

void tx_policy_finish(uint32_t now, uint8_t length, bool sent)
{
    uint8_t charge = TX_RESERVE_UNITS;
    if (!pending)
        return;
    if (policy_measurement_invalid()) {
        flags |= TX_FLAG_TIMING_FAULT;
    } else if (sent) {
        charge = policy_charge(length);
        if (!charge || charge > TX_RESERVE_UNITS) {
            flags |= TX_FLAG_TIMING_FAULT;
            charge = TX_RESERVE_UNITS;
        }
    }
    tx_policy_wait(now);
    buckets[slot] += charge;
    used += charge;
    pending = false;
    last_end = (uint16_t)now;
    off_pending = true;
}
