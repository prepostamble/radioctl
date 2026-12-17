// SPDX-License-Identifier: GPL-2.0-only
#pragma once
/* Serial bit clock, active-low chip select, independent of timer capture. */
static uint32_t selected;
static uint8_t shift(unsigned i, uint8_t value)
{
    uint8_t out = 0;
    for (uint8_t mask = 128; mask; mask >>= 1)
        if (board_shift_bit(i, (value & mask) != 0))
            out |= mask;
    return out;
}

static void platform_exchange(unsigned i, const uint8_t *tx, unsigned sent,
                              uint8_t *rx, unsigned received)
{
    assert(!selected && !masked);
    selected = UINT32_C(1) << i;
    while (sent--)
        (void)shift(i, *tx++);
    while (received--)
        *rx++ = shift(i, 0) ^ (fault[i] ? 1 : 0);
    selected = 0;
}
