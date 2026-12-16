// SPDX-License-Identifier: GPL-2.0-only
#include "scanner.h"

#include <assert.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>

enum {
    RX_DONE = 0x002, PREAMBLE = 0x004, HEADER = 0x010, BAD_HEADER = 0x020,
    CRC_ERROR = 0x040, CAD_DONE = 0x080, ACTIVITY = 0x100, RX_TIMEOUT = 0x200,
};

static uint32_t time_us;
static uint32_t busy_until;
static bool enabled = true;
static bool released;
static bool rxen;
static bool stuck;
static bool mask_dio1;
static uint16_t pending;
static uint16_t errors;
static uint16_t inject_after_read;
static uint16_t inject_after_clear;
static uint16_t inject_during_payload;
static uint8_t radio_mode;
static uint8_t op_count[256];
static uint8_t last_frequency[4];
static uint8_t last_sync[2];
static uint8_t last_modulation[4];
static uint8_t last_packet[6];
static uint8_t last_cad[7];
static uint8_t last_image[2];
static uint8_t resets;
static uint8_t rtc_stops;
static uint8_t rtc_clears;
static const uint8_t payload[] = "A packet from the simulated SX1262";
static bool full_payload;

uint32_t scan_io_now(void) { return time_us; }
bool scan_io_enabled(void) { return enabled; }

bool scan_io_busy(void)
{
    return stuck || (int32_t)(time_us - busy_until) < 0;
}

bool scan_io_irq(void) { return pending != 0 && !mask_dio1; }

void scan_io_reset(bool level)
{
    released = level;
#ifdef TEST_TX_PINS
    P1_5 = level;
    if (!level)
        P3_2 = false;
#endif
    if (!level) {
        ++resets;
        pending = 0;
        radio_mode = 0;
    }
}

void scan_io_rxen(bool level) { rxen = level; }

void scan_io_spi(const uint8_t *tx, uint8_t sent, uint8_t *rx, uint8_t received)
{
    uint8_t i;

    assert(!scan_io_busy() && enabled && released);
    assert(tx[0] != 0x83);
    ++op_count[tx[0]];
    time_us += 18 * (sent + received);
    busy_until = time_us + 30;
    switch (tx[0]) {
    case 0x02:
        assert(sent == 3);
        pending &= ~((uint16_t)tx[1] << 8 | tx[2]);
        pending |= inject_after_clear;
        inject_after_clear = 0;
        break;
    case 0x08:
        assert(sent == 9 && tx[1] == 3 && tx[2] == 0xf6);
        assert(tx[3] == tx[1] && tx[4] == tx[2] && !tx[5] && !tx[6] && !tx[7] && !tx[8]);
        break;
    case 0x0d:
        if (tx[1] == 9) {
            assert(sent == 4);
            if (tx[2] == 2) {
                assert(tx[3] == 0);
                ++rtc_stops;
            } else {
                assert(tx[2] == 0x44 && tx[3] == 0x42);
                ++rtc_clears;
            }
        } else if (tx[2] == 0x40) {
            assert(tx[1] == 7);
            assert(sent == 5);
            memcpy(last_sync, tx + 3, 2);
        } else {
            assert(tx[2] == 0x36 && tx[3] == 0x14);
        }
        break;
    case 0x11:
        rx[0] = 1;
        break;
    case 0x12:
        rx[0] = pending >> 8;
        rx[1] = pending;
        pending |= inject_after_read;
        inject_after_read = 0;
        break;
    case 0x13:
        rx[0] = full_payload ? 255 : sizeof(payload) - 1;
        rx[1] = 250;
        break;
    case 0x14:
        rx[0] = 201;
        rx[1] = (uint8_t)-9;
        rx[2] = 180;
        break;
    case 0x15:
        assert(radio_mode == 0x50);
        rx[0] = 165;
        break;
    case 0x17:
        rx[0] = errors >> 8;
        rx[1] = errors;
        break;
    case 0x1d:
        rx[0] = tx[1] == 9 ? 0x40 : tx[2] == 0x36 ? 0x10 : 0x14;
        if (received == 2)
            rx[1] = 0x24;
        break;
    case 0x1e:
        assert(sent == 3 && !tx[2] && received <= 16);
        for (i = 0; i < received; ++i) {
            uint8_t index = tx[1] - 250 + i;

            rx[i] = full_payload ? index : payload[index];
        }
        pending |= inject_during_payload;
        inject_during_payload = 0;
        break;
    case 0x80:
        radio_mode = tx[1] ? 0x30 : 0x20;
        break;
    case 0x82:
        assert(rxen && tx[1] == 255 && tx[2] == 255 && tx[3] == 255);
        radio_mode = 0x50;
        break;
    case 0x86:
        memcpy(last_frequency, tx + 1, 4);
        break;
    case 0x88:
        assert(sent == 8 && tx[4] == 1);
        memcpy(last_cad, tx + 1, 7);
        break;
    case 0x8b:
        memcpy(last_modulation, tx + 1, 4);
        break;
    case 0x8c:
        memcpy(last_packet, tx + 1, 6);
        break;
    case 0x93:
        assert(tx[1] == 0x30);
        break;
    case 0x97:
        assert(tx[1] == 2);
        break;
    case 0x98:
#ifdef CTL_FIXED_IMAGE_FREQ1
        assert(sent == 3 && tx[1] == CTL_FIXED_IMAGE_FREQ1 && tx[2] == CTL_FIXED_IMAGE_FREQ2);
#else
        assert(sent == 3 && tx[2] - tx[1] == 6);
#endif
        memcpy(last_image, tx + 1, 2);
        break;
    case 0x9f:
        assert(!"Timed RX must keep the default header-gated timer");
        break;
    case 0xc0:
        rx[0] = radio_mode;
        break;
    case 0xc5:
        assert(rxen);
        radio_mode = 0x30;
        break;
    default:
        break;
    }
}

static void run(unsigned ticks)
{
    while (ticks--) {
        time_us += 50;
        scan_tick();
    }
}

static inline void wait_op(uint8_t opcode, uint8_t count)
{
    unsigned ticks = 30000;

    while (op_count[opcode] < count && ticks--)
        run(1);
    assert(op_count[opcode] == count);
}

static void raise_irq(uint16_t flags)
{
    if ((flags & RX_TIMEOUT) || ((flags & CAD_DONE) && !(flags & ACTIVITY)))
        radio_mode = 0x20;
    else if (flags & (RX_DONE | CRC_ERROR))
        radio_mode = scan_mode ? 0x30 : 0x50;
    else if ((flags & (CAD_DONE | ACTIVITY)) == (CAD_DONE | ACTIVITY))
        radio_mode = 0x50;
    pending |= flags;
    run(12);
}
