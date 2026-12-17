// SPDX-License-Identifier: GPL-2.0-only
#pragma once
/* Polled level inputs and a 1 kHz wrapping counter. */
static uint32_t ticks;
static struct { bool enabled, complete, fault; bool selected; } ports[32];
#define platform_ms() ticks
#define test_advance(ms) (ticks += (ms))
#define platform_read(i) ports[i].enabled
#define test_enable(i, value) (ports[i].enabled = (value))
#define test_complete(i) (ports[i].complete = true)
#define test_fault(i, value) (ports[i].fault = (value))
static bool platform_take(unsigned i)
{
    bool level = ports[i].complete;
    ports[i].complete = false;
    return level;
}
/* Synchronous byte-wide shift peripheral, one CS per burst. */
static void platform_exchange(unsigned i, const uint8_t *tx, unsigned sent,
                              uint8_t *rx, unsigned received)
{
    assert(!ports[i].selected);
    ports[i].selected = true;
    while (sent--)
        (void)board_shift(i, *tx++);
    while (received--)
        *rx++ = ports[i].fault ? 0xff : board_shift(i, 0);
    ports[i].selected = false;
}
