// SPDX-License-Identifier: GPL-2.0-only
/* Packet FSK. Channel selector, rate divider and short/long FIFO framing. */
static struct { uint8_t channel, divider, format; } registers;
#define rx_limit() (registers.format ? CTL_MAX_RX : 8)
#define tx_limit() (registers.format ? CTL_MAX_TX : 8)
#include "peripheral.h"

static bool backend_configure(bool acquire)
{
    if (acquire || in_length != 4 + CTL_PHY_2_SIZE || request[4] != 2)
        return false;
    uint32_t channel = word(CTL_PHY_2_23_OFFSET), rate = word(CTL_PHY_2_20_OFFSET);
    uint32_t format = word(CTL_PHY_2_25_OFFSET);
    if (channel > 1 || format > 1 || (rate != 9600 && rate != 19200))
        return false;
    registers.channel = channel;
    registers.divider = rate == 9600 ? 2 : 1;
    registers.format = format;
    return true;
}

static void backend_encode_configuration(bool effective)
{
    (void)effective;
    append(2);
    append_long(registers.channel);
    append_long(19200 / registers.divider);
    append_long(registers.format);
}

#if CTL_HAS_TX
static uint32_t airtime_ms(unsigned n)
{
    /* Six bytes of preamble/sync plus the two hardware CRC bytes. */
    return ((n + 8) * 8000U * registers.divider + 19199) / 19200;
}

#ifdef FW_DEFERRED_TX
static uint8_t backend_tx_start(const uint8_t *data, request_size_t n)
{
    return launch(data, n) ? CTL_PENDING : CTL_FAILED;
}
#else
static bool backend_send(const uint8_t *data, request_size_t n)
{
    if (!budget_ok() || !launch(data, n))
        return false;
    /* The memory-only synchronous FIFO completes within this call. */
    stop();
    return true;
}
#endif
#endif
