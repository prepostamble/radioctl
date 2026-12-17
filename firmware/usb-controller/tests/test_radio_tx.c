// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "sx_bus.h"
#include "radio_rx.h"
#include "policy.h"
#ifdef CONTROLLER_UK_TX
#include "tx_policy.h"
#define EXPECTED_TIMEOUT 450
#define EXPECTED_CUTOFF 500
#else
#define EXPECTED_TIMEOUT 200
#define EXPECTED_CUTOFF 300
#endif

bool P1_1, P1_5, P3_2, P3_3, P3_4;

enum scenario { COMPLETE, NO_IRQ, HARDWARE_TIMEOUT, DISABLED, REJECT_PA, TRANSFER_FAILED };
static enum scenario scenario;
static uint32_t now, start;
static uint8_t transactions;
static bool ready, frequency_set, modulation_set, power_set, packet_set, buffer_set;
static unsigned launches;
static uint8_t previous, payload_length;

uint32_t millis(void)
{
    return now;
}

bool radio_tx_release(void)
{
    return ready;
}

void delay(uint32_t ms)
{
    assert(P3_3 && !P3_4);
    now += ms;
    if (scenario == DISABLED && now - start == 7)
        P1_1 = false;
    if (scenario == COMPLETE && now - start == 72)
        P3_2 = true;
    if (scenario == HARDWARE_TIMEOUT && now - start == EXPECTED_TIMEOUT)
        P3_2 = true;
}

bool sx_transfer(const uint8_t *cmd, platform_spi_size_t length, uint8_t *reply, uint8_t reply_len)
{
    ++transactions;
    assert(P3_3 == (cmd[0] == 0x83));
    assert(P1_5 && !P3_4);
    switch (cmd[0]) {
    case 0x86:
#ifdef CONTROLLER_UK_TX
        assert(length == 5 && !memcmp(cmd + 1, (uint8_t[]){0x36, 0x58, 0x66, 0x66}, 4));
#else
        assert(length == 5 && !memcmp(cmd + 1, (uint8_t[]){0x36, 0x41, 0x99, 0x9a}, 4));
#endif
        frequency_set = true;
        break;
    case 0x8b:
        assert(length == 5 && !memcmp(cmd + 1, (uint8_t[]){7, 4, 1, 0}, 4));
        modulation_set = true;
        break;
    case 0x8e:
        assert(length == 3 && cmd[1] == 0 && cmd[2] == 4);
        power_set = true;
        break;
    case 0x8c:
        assert(length == 7 && !memcmp(cmd + 1, (uint8_t[]){0, 8, 0, payload_length, 1, 0}, 6));
        packet_set = true;
        break;
    case 0x0e:
        assert(length == 2U + payload_length && cmd[1] == 0);
        for (unsigned i = 0; i < payload_length; ++i)
            assert(cmd[2 + i] == i + 1);
        buffer_set = true;
        break;
    case 0x83:
        assert(frequency_set && modulation_set && power_set && packet_set && buffer_set);
        assert(length == 4 && !cmd[1] && (unsigned)cmd[2]*256 + cmd[3] == 64*EXPECTED_TIMEOUT);
        start = now;
        launches++;
        if (scenario == TRANSFER_FAILED) {
            now += 100;
            return false;
        }
        break;
    case 0x12:
        assert(reply_len == 2);
        reply[0] = scenario == HARDWARE_TIMEOUT ? 2 : 0;
        reply[1] = scenario == COMPLETE ? 1 : 0;
        break;
    case 0x1d:
        assert(reply_len == 1);
        reply[0] = 0;
        break;
    case 0xc0:
        assert(reply_len == 1);
        reply[0] = scenario == REJECT_PA && previous == 0x95 ? 0x28 : 0x24;
        break;
    }
    previous = cmd[0];
    return true;
}

static void reset_fixture(enum scenario selected)
{
    scenario = selected;
    P1_1 = P1_5 = P3_4 = ready = true;
    P3_2 = P3_3 = false;
    frequency_set = modulation_set = power_set = packet_set = buffer_set = false;
    launches = 0;
    transactions = 0;
    previous = 0;
    start = 0;
    now = UINT32_MAX - 25;
#ifdef CONTROLLER_UK_TX
    tx_policy_init(now - TX_QUARANTINE_MS);
    tx_policy_arm();
    assert(tx_policy_admit(now) == 0);
#else
    now -= CTL_TX_QUIET_MS;
    policy_init();
    now += CTL_TX_QUIET_MS;
    assert(policy_admit(32) == CTL_REPLY_OK);
#endif
}

int main(void)
{
    uint8_t frame[2 + RADIO_TX_MAX_PAYLOAD] = {0};

    for (uint8_t i = 0; i < RADIO_TX_MAX_PAYLOAD; ++i)
        frame[2 + i] = i + 1;

    payload_length = 32;
    reset_fixture(COMPLETE);
    assert(radio_transmit(frame, 32) && launches == 1 && now - start == 72);
    assert(transactions == 25);
    assert(!P3_3 && !P1_5);
#ifdef CONTROLLER_UK_TX
    assert(tx_rf_ms == 72);
    tx_policy_finish(now, 32, true);
    assert(tx_policy_used() == 10);
#else
    policy_finish(32, true);
#endif
    assert(!radio_transmit(frame, 32) && launches == 1);

    payload_length = RADIO_TX_MAX_PAYLOAD;
    reset_fixture(NO_IRQ);
    assert(!radio_transmit(frame, payload_length) && launches == 1 && now - start == EXPECTED_CUTOFF);
    assert(!P3_3 && !P1_5);
#ifdef CONTROLLER_UK_TX
    tx_policy_finish(now, payload_length, false);
    assert(tx_policy_used() == TX_RESERVE_UNITS);
#endif

    reset_fixture(HARDWARE_TIMEOUT);
    assert(!radio_transmit(frame, payload_length) && launches == 1 && now - start == EXPECTED_TIMEOUT);
    assert(!P3_3 && !P1_5);

    reset_fixture(DISABLED);
    assert(!radio_transmit(frame, payload_length) && launches == 1 && now - start == 7);
    assert(!P3_3 && !P1_5);

    reset_fixture(REJECT_PA);
    assert(!radio_transmit(frame, payload_length) && launches == 0 && !P3_3 && !P1_5);

    reset_fixture(TRANSFER_FAILED);
    assert(!radio_transmit(frame, payload_length) && launches == 1 && !P3_3 && !P1_5);
#ifdef CONTROLLER_UK_TX
    assert(tx_rf_ms == 100);
    tx_policy_finish(now, payload_length, false);
    assert(tx_policy_used() == TX_RESERVE_UNITS);
#endif

    reset_fixture(COMPLETE);
    assert(!radio_transmit(frame, 0) && launches == 0);
#ifndef CONTROLLER_UK_TX
    assert(!radio_transmit(frame, 33) && launches == 0);
#endif
    ready = false;
    assert(!radio_transmit(frame, payload_length) && launches == 0);
    ready = true;
    P1_1 = false;
    assert(!radio_transmit(frame, payload_length) && launches == 0);
    puts("TX command bytes, length limits, denied and failed starts, TxDone, IRQ timeout, host cutoff, and W_DISABLE passed with simulated SPI/GPIO");
}
