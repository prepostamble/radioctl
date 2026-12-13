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
    /* Explicit LoRa SF7/BW125/CR4/5, CRC on, DE=0, preamble=8.
     * Quarter-symbols = 81 + 20*ceil((8*PL+16)/28).
     * A quarter-symbol is 32/125 ms. Add 4 ms RF margin and round up. */
#define CHARGE(n) (((81U + 20U * ((8U * (n) + 43U) / 28U)) * 32U + 1749U) / 1250U)
    static const __code uint8_t charge[] = {
        0, CHARGE(1), CHARGE(2), CHARGE(3), CHARGE(4), CHARGE(5), CHARGE(6), CHARGE(7),
        CHARGE(8), CHARGE(9), CHARGE(10), CHARGE(11), CHARGE(12), CHARGE(13), CHARGE(14), CHARGE(15),
        CHARGE(16), CHARGE(17), CHARGE(18), CHARGE(19), CHARGE(20), CHARGE(21), CHARGE(22), CHARGE(23),
        CHARGE(24), CHARGE(25), CHARGE(26), CHARGE(27), CHARGE(28), CHARGE(29), CHARGE(30), CHARGE(31), CHARGE(32),
    };
#undef CHARGE
    return charge[length];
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

    if (tx_rf_ms >= 310U) {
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
