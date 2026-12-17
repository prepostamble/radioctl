// SPDX-License-Identifier: GPL-2.0-only
#pragma once
/* Synthetic slave. Three-byte shift register, polled or clocked bitwise.
 * No device register layout belongs to a platform implementation. */
static uint32_t serial[FW_RADIOS];
static inline bool board_shift_bit(unsigned i, bool input)
{
    bool result = (serial[i] >> 23) & 1;
    serial[i] = (serial[i] << 1) | input;
    return result;
}

static inline uint8_t board_shift(unsigned i, uint8_t value)
{
    uint8_t result = serial[i] >> 16;
    serial[i] = (serial[i] << 8) | value;
    return result;
}
#include "io.h"
#define platform_irq_take() platform_take(fw_index)
#define platform_spi(tx, n, rx, m) platform_exchange(fw_index, tx, n, rx, m)
