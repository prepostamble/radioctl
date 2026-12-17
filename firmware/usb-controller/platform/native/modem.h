// SPDX-License-Identifier: GPL-2.0-only
#pragma once
/* Polled level inputs and a 1 kHz wrapping counter. */
static uint32_t ticks;
static struct { bool enabled, complete, fault; uint8_t channel; } ports[32];
#define platform_ms() ticks
#define test_advance(ms) (ticks += (ms))
#define platform_enabled(i) ports[i].enabled
#define test_enable(i, value) (ports[i].enabled = (value))
#define test_complete(i) (ports[i].complete = true)
#define test_fault(i, value) (ports[i].fault = (value))
static bool completion_take(unsigned i)
{
    bool level = ports[i].complete;
    ports[i].complete = false;
    return level;
}
static bool write_channel(unsigned i, uint8_t code)
{
    if (ports[i].fault)
        return false;
    ports[i].channel = code;
    return true;
}
