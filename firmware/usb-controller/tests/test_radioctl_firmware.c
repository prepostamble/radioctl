// SPDX-License-Identifier: GPL-2.0-only
/* Drive the real CDC parser and radio operation FSM through text frames. */
#define FW_ROM __code
#define RADIOCTL_DESCRIPTOR
#include "sim_sx1262.h"

#ifndef RADIOCTL_SIM_SKETCH
#define RADIOCTL_SIM_SKETCH "../targets/controller/usb_controller.ino"
#endif
#include RADIOCTL_SIM_SKETCH

bool P1_1 = true, P3_2;
volatile bool UpPoint2BusyFlag;
static char host_line[640];
static size_t host_at, host_length;
static uint8_t per_flush;
static bool lost;
static uint32_t first_tx_us, last_rx_us;
static uint32_t max_reply_us, replies_measured;
#ifdef CONTROLLER_UK_TX
static uint32_t clock_offset_ms;
static bool usb_online = true, tx_fail, expiry_tick;
#endif

bool USBSerial(void)
{
#ifdef CONTROLLER_UK_TX
    return usb_online;
#else
    return true;
#endif
}
bool radioctl_usb_session_lost(void)
{
    bool previous = lost;
    lost = false;
    return previous;
}

uint8_t USBSerial_available(void)
{
    size_t count = host_length - host_at;
    return count > 64 ? 64 : (uint8_t)count;
}
char USBSerial_read(void)
{
    char value = host_line[host_at++];
    if (value == '\n') {
        last_rx_us = time_us;
        first_tx_us = 0;
    }
    return value;
}
uint8_t USBSerial_write(char value)
{
    assert(++per_flush < 64);
    if (value == '@' && !first_tx_us && last_rx_us) {
        uint32_t delay_us = time_us - last_rx_us;
        if (delay_us > max_reply_us)
            max_reply_us = delay_us;
        ++replies_measured;
        first_tx_us = time_us;
    }
    putchar(value);
    return 1;
}
void USBSerial_flush(void)
{
    per_flush = 0;
    fflush(stdout);
}
uint32_t millis(void)
{
#ifdef CONTROLLER_UK_TX
    if (expiry_tick) {
        expiry_tick = false;
        clock_offset_ms = TX_QUARANTINE_MS - time_us / 1000;
        return TX_QUARANTINE_MS - 1;
    }
    return clock_offset_ms + time_us / 1000;
#else
    return time_us / 1000;
#endif
}
#ifdef TEST_TX_PINS
#include "sim_tx_pins.h"
#else
void board_init_radio_pins(void) {}
#ifdef CONTROLLER_TX
bool radio_transmit(uint8_t *bytes, uint8_t length)
{
    assert(length);
#if RADIO_TX_MAX_PAYLOAD < 255
    assert(length <= RADIO_TX_MAX_PAYLOAD);
#endif
    assert(radio_tx_release());
    bytes[0] = 0x0e;
    bytes[1] = 0;
#ifdef CONTROLLER_UK_TX
    assert(tx_policy_pending());
    tx_rf_ms = tx_fail ? 300 : 65;
    clock_offset_ms += tx_rf_ms;
    if (tx_fail) {
        tx_fail = false;
        return false;
    }
#endif
    return true;
}
#endif

#endif

static void advance(unsigned ticks)
{
    while (ticks--) {
        time_us += 50;
        loop();
    }
}

int main(void)
{
    unsigned frames;
    setup();
    run(1000);
    assert(radio_state() == CTL_IDLE);
    while (fgets(host_line, sizeof(host_line), stdin)) {
        host_at = 0;
        host_length = 0;
        if (host_line[0] == '@')
            host_length = strlen(host_line);
        else if (!strcmp(host_line, ":quiet\n"))
            raise_irq(CAD_DONE);
        else if (!strcmp(host_line, ":cad\n"))
            raise_irq(CAD_DONE | ACTIVITY);
        else if (!strcmp(host_line, ":preamble\n"))
            raise_irq(PREAMBLE);
        else if (!strcmp(host_line, ":header\n"))
            raise_irq(HEADER);
        else if (!strcmp(host_line, ":packet\n")) {
            full_payload = true;
            raise_irq(RX_DONE | RX_TIMEOUT);
        } else if (!strcmp(host_line, ":disconnect-during-read\n")) {
            uint8_t reads = op_count[0x1e];
            full_payload = true;
            raise_irq(RX_DONE);
            for (frames = 0; frames < 1000 && op_count[0x1e] == reads; ++frames)
                advance(1);
            assert(op_count[0x1e] != reads);
            lost = true;
        } else if (!strcmp(host_line, ":crc\n"))
            raise_irq(RX_DONE | CRC_ERROR);
        else if (!strcmp(host_line, ":header-error\n"))
            raise_irq(BAD_HEADER);
        else if (!strcmp(host_line, ":disable\n"))
            P1_1 = enabled = false;
        else if (!strcmp(host_line, ":enable\n"))
            P1_1 = enabled = true;
        else if (!strcmp(host_line, ":long\n"))
            time_us += 40001000;
#ifdef CONTROLLER_UK_TX
        else if (!strncmp(host_line, ":skip:", 6)) {
            unsigned long amount;
            assert(sscanf(host_line + 6, "%lu", &amount) == 1);
            clock_offset_ms += (uint32_t)amount;
        } else if (!strcmp(host_line, ":expiry-tick\n"))
            expiry_tick = true;
        else if (!strcmp(host_line, ":usb-off\n"))
            usb_online = false;
        else if (!strcmp(host_line, ":usb-on\n"))
            usb_online = true;
        else if (!strcmp(host_line, ":policy-reset\n"))
            setup();
        else if (!strcmp(host_line, ":tx-fail\n"))
            tx_fail = true;
#endif
#ifdef TEST_TX_PINS
        else if (!strcmp(host_line, ":write-buffer\n")) {
            printf(":%u ", launches);
            for (unsigned i = 0; i < captured_length; ++i)
                printf("%02x", captured[i]);
            puts("");
            fflush(stdout);
            continue;
        }
#endif
        else if (!strcmp(host_line, ":eol\n")) {
            host_line[0] = '\n';
            host_length = 1;
        } else if (!strncmp(host_line, ":fragment:", 10)) {
            size_t size = strlen(host_line) - 11;
            memmove(host_line, host_line + 10, size);
            host_length = size;
        } else if (!strncmp(host_line, ":advance:", 9)) {
            unsigned long amount;
            assert(sscanf(host_line + 9, "%lu", &amount) == 1);
            time_us += (uint32_t)amount;
        } else if (!strcmp(host_line, ":usb-cycle\n"))
            lost = true;
        else if (!strcmp(host_line, ":backpressure\n"))
            UpPoint2BusyFlag = true;
        else if (!strcmp(host_line, ":drain\n"))
            UpPoint2BusyFlag = false;
        else if (!strcmp(host_line, ":usb-metrics\n")) {
            printf(":%lu %lu\n", (unsigned long)replies_measured, (unsigned long)max_reply_us);
            fflush(stdout);
            continue;
        } else if (!strcmp(host_line, ":expire\n"))
            time_us += 400000;
        else if (!strcmp(host_line, ":fault\n"))
            stuck = true;
        else if (!strcmp(host_line, ":unstick\n"))
            stuck = false;
        else if (!strcmp(host_line, ":cad-count\n")) {
            printf(":%u\n", op_count[0xc5]);
            fflush(stdout);
            continue;
        } else if (!strcmp(host_line, ":spi-counts\n")) {
            printf(":%u %u %u %u %u %u\n", op_count[0x86], op_count[0x8b], op_count[0x8c],
                   op_count[0x88], op_count[0x0d], op_count[0xc0]);
            fflush(stdout);
            continue;
        } else if (!strcmp(host_line, ":phy-writes\n")) {
            printf(":%u\n", op_count[0x86] + op_count[0x8b] + op_count[0x8c] + op_count[0x88]);
            fflush(stdout);
            continue;
        } else if (!strcmp(host_line, ":spi-frequency\n")) {
            printf(":%u %02x%02x %02x%02x%02x%02x\n", op_count[0x98], last_image[0], last_image[1],
                   last_frequency[0], last_frequency[1], last_frequency[2], last_frequency[3]);
            fflush(stdout);
            continue;
        } else
            assert(!"unrecognized harness input");
        for (frames = 0; frames < 1000; ++frames)
            advance(1);
        printf(":ok\n");
        fflush(stdout);
    }
}
