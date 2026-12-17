// SPDX-License-Identifier: GPL-2.0-only
#ifndef CONTROLLER_RADIO_RX_H
#define CONTROLLER_RADIO_RX_H

#include <stdbool.h>
#include <stdint.h>
#include "platform.h"
#include "radioctl_abi.h"

struct radio_profile {
    uint32_t frequency_hz;
    uint16_t bandwidth_half_khz;
    uint16_t preamble_symbols;
    uint8_t spreading_factor;
    uint8_t coding_rate;
    uint8_t sync_word;
};

#define RADIO_TX_MAX_PAYLOAD CTL_MAX_TX
#define RADIO_RX_MAX_PAYLOAD CTL_MAX_RX
#define RADIO_SF_MIN CTL_PHY_1_3_MIN
#define RADIO_SF_MAX CTL_PHY_1_3_MAX
#define RADIO_CR_MIN CTL_PHY_1_4_MIN
#define RADIO_CR_MAX CTL_PHY_1_4_MAX
#define RADIO_DEFAULT_PREAMBLE_SYMBOLS 8

struct radio_packet {
    uint8_t length;
    uint8_t payload[RADIO_RX_MAX_PAYLOAD];
};

#ifdef CONTROLLER_TX
#define RADIO_TX_QUIET_MS CTL_TX_QUIET_MS
#define RADIO_TX_FREQUENCY_HZ CTL_TX_HZ
bool radio_tx_profile_ready(void);
bool radio_tx_release(void);
/* The scanner supplies a mutable SPI frame with two reserved prefix bytes. */
bool radio_transmit(uint8_t *frame, uint8_t length);
#endif

#endif
