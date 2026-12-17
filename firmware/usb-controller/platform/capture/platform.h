// SPDX-License-Identifier: GPL-2.0-only
#pragma once
/* Synthetic interrupt controller and free-running down-counter, 4 ticks/ms.
 * A masked edge remains pending until acknowledged in foreground. */
#include <assert.h>
#include <stdint.h>
#include <stdbool.h>
#define FW_ROM
#define FW_FAST
#define FW_BIT bool
#define FW_PARAM
#define FW_INPUT
#define FW_OUTPUT
#define FW_HELPER inline
#define FW_CHECK assert
static uint64_t countdown;
static uint32_t latched, masked;
static bool pins[32], fault[32];
static uint8_t registers[32];
#define platform_enter(saved) do { (saved) = masked; masked = 1; } while (0)
#define platform_leave(saved) (masked = (saved))
#define platform_ms() ((uint32_t)((UINT64_MAX - countdown) / 4))
#define platform_init() (countdown = UINT64_MAX)
#define test_advance(ms) (countdown -= (uint64_t)(ms) * 4)
#define test_complete(i) (latched |= UINT32_C(1) << (i))
static bool completion_take(unsigned i)
{
    uint32_t bit = UINT32_C(1) << i, saved;
    platform_enter(saved);
    bool found = (latched & bit) != 0;
    latched &= ~bit;
    platform_leave(saved);
    return found;
}
static bool write_channel(unsigned i, uint8_t code)
{
    assert(!masked);
    registers[i] = code;
    return !fault[i] && registers[i] == code;
}
#define platform_enabled(i) pins[i]
#define test_fault(i, value) (fault[i] = (value))
#define test_enable(i, value) (pins[i] = (value))
