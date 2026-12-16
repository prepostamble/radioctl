// SPDX-License-Identifier: GPL-2.0-only
#include "tx_policy.h"

#ifdef CONTROLLER_UK_TX
static __xdata uint16_t buckets[TX_BUCKET_COUNT];
static __pdata uint32_t epoch;
static __pdata uint16_t used, last_end;
__pdata uint16_t tx_rf_ms;
static __pdata uint8_t slot;
static __pdata uint8_t flags;
static __bit pending, off_pending;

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

uint8_t tx_policy_estimate(uint8_t length)
{
    /* Last payload length for each consecutive 10 ms charge starting at 3.
     * SF7/BW125, CR4/5, explicit header, CRC, DE=0, preamble=8.
     * ceil(((81 + 20*ceil((8*PL+16)/28))*256 us + 4000 us) / 10000 us).
     * The exhaustive host test checks every entry independently. */
    static const __code uint8_t last[] = {
        1, 5, 12, 19, 26, 33, 40, 47, 54, 61, 68, 75, 82,
        89, 96, 103, 110, 117, 124, 131, 138, 145, 148, 155, 162, 169,
        176, 183, 190, 197, 204, 211, 218, 225, 232, 239, 246, 253, 255,
    };
    uint8_t i = 0;
    if (!length)
        return 0;
    while (length > last[i])
        ++i;
    return i + 3;
}

uint32_t tx_policy_admit(uint32_t now)
{
    uint32_t wait;

    if ((flags & (TX_FLAG_ARMED | TX_FLAG_TIMING_FAULT)) != TX_FLAG_ARMED || pending)
        return TX_POLICY_CLOSED;
    wait = tx_policy_wait(now);
    if (!wait) {
        pending = true;
        tx_rf_ms = 0;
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

    if (tx_rf_ms >= TX_FAULT_MS) {
        /* Timing outside the validated envelope. Charge the reservation and
         * require a new boot quarantine before TX can be authorised again. */
        flags |= TX_FLAG_TIMING_FAULT;
    } else if (sent) {
        /* Enclose timer quantization and a slow clock (10 ms per 8 ticks) alongside the
         * nominal PHY estimate. Uncertain outcomes keep the whole reserve. */
        uint8_t envelope = (uint8_t)((tx_rf_ms + 11U) >> 3);
        charge = tx_policy_estimate(length);
        if (envelope > charge)
            charge = envelope;
    }
    tx_policy_wait(now);
    buckets[slot] += charge;
    used += charge;
    pending = false;
    last_end = (uint16_t)now;
    off_pending = true;
}
#endif
