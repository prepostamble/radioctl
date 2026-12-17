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

#ifdef CONTROLLER_UK_TX
#define RADIO_TX_MAX_PAYLOAD 255
#else
#define RADIO_TX_MAX_PAYLOAD 32
#endif
#define RADIO_RX_MAX_PAYLOAD 255
#define RADIO_FREQ_MIN_HZ 850000000UL
#define RADIO_FREQ_MAX_HZ 930000000UL
#define RADIO_SF_MIN 7U
#define RADIO_SF_MAX 12U
#define RADIO_CR_MIN 5U
#define RADIO_CR_MAX 8U
#define RADIO_MAX_PREAMBLE 65535
#define RADIO_DEFAULT_PREAMBLE_SYMBOLS 8
#ifndef RX_PREAMBLE_SYMBOLS
#define RX_PREAMBLE_SYMBOLS RADIO_DEFAULT_PREAMBLE_SYMBOLS
#endif
#if RX_PREAMBLE_SYMBOLS < 1 || RX_PREAMBLE_SYMBOLS > RADIO_MAX_PREAMBLE
#error Select a preamble length from 1 to 65535 symbols
#endif

struct radio_packet {
    uint8_t length;
    uint8_t payload[RADIO_RX_MAX_PAYLOAD];
};

#ifdef CONTROLLER_TX
#define RADIO_TX_QUIET_MS 40000UL
#ifdef CONTROLLER_UK_TX
#define RADIO_TX_FREQUENCY_HZ 869525000UL
#else
#define RADIO_TX_FREQUENCY_HZ 868100000UL
#endif
bool radio_tx_profile_ready(void);
bool radio_tx_release(void);
/* The scanner supplies a mutable SPI frame with two reserved prefix bytes. */
bool radio_transmit(uint8_t *frame, uint8_t length);
#endif

#endif
