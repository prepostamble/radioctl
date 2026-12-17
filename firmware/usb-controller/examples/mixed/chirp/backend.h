// SPDX-License-Identifier: GPL-2.0-only
/* Chirp modem. Fixed coding and bandwidth, discrete synthesizer settings. */
#define rx_limit() CTL_MAX_RX
#define tx_limit() CTL_MAX_TX
#include "peripheral.h"

static uint32_t frequency;
static uint8_t spreading;

static bool backend_configure(bool acquire)
{
    if (acquire || in_length != 4 + CTL_PHY_1_SIZE || request[4] != 1)
        return false;
    uint32_t hz = word(CTL_PHY_1_1_OFFSET), sf = word(CTL_PHY_1_3_OFFSET);
    if ((hz != 868100000 && hz != 868300000) || word(CTL_PHY_1_2_OFFSET) != 125000 ||
        (sf != 7 && sf != 8))
        return false;
    frequency = hz;
    spreading = sf;
    return true;
}

static void backend_encode_configuration(bool effective)
{
    (void)effective;
    append(1);
    append_long(frequency);
    append_long(125000);
    append_long(spreading);
}

/* Explicit header, CRC, 8-symbol preamble, 4/5 and no LDRO, rounded up. */
static uint32_t airtime_ms(unsigned n)
{
    unsigned block = 4 * spreading;
    /* ceil((8*n + 44 - block) / block) */
    unsigned groups = (8*n + 43) / block;
    return ((81 + 20*groups) * (2U << spreading) + 999) / 1000;
}

static uint8_t backend_tx_start(const uint8_t *data, request_size_t n)
{
    return launch(data, n) ? CTL_PENDING : CTL_FAILED;
}
