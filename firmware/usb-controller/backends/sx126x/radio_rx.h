// SPDX-License-Identifier: GPL-2.0-only
#ifndef CONTROLLER_RADIO_RX_H
#define CONTROLLER_RADIO_RX_H

#include <stdbool.h>
#include <stdint.h>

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
#ifndef CONTROLLER_RADIOCTL
    int8_t rssi_dbm;
    int8_t snr_db;
#endif
    uint8_t payload[RADIO_RX_MAX_PAYLOAD];
};

enum radio_read_result {
    RADIO_READ_ERROR,
    RADIO_NO_PACKET,
    RADIO_PACKET_RECEIVED,
};

struct clock_attempt {
    uint8_t command;
    uint8_t xosc_status;
    uint16_t errors;
    bool xosc_status_valid;
    bool errors_valid;
};

struct radio_diagnostics {
    uint8_t status;
    uint8_t packet_type;
    uint8_t output_faults;
    uint8_t xosc_status;
    uint8_t packet_trace[3];
    uint8_t version_trace[10];
    uint16_t errors;
    uint16_t tcxo_mv;
    struct clock_attempt tcxo_1800;
    struct clock_attempt tcxo_2200;
    bool busy_seen;
    bool status_valid;
    bool xosc_requested;
    bool xosc_status_valid;
    bool packet_type_valid;
    bool packet_trace_valid;
    bool version_trace_valid;
    bool errors_valid;
};

/* Zero on success, otherwise the failed SX126x opcode (0x01 for reset). */
uint8_t radio_start_rx(struct radio_diagnostics *diagnostics,
                       const __xdata struct radio_profile *profile);
enum radio_read_result radio_read_packet(struct radio_packet *packet);
/* Read the magnitude of the instantaneous RSSI in 0.5 dB steps while in RX. */
bool radio_read_rssi(uint8_t *magnitude);

#ifdef CONTROLLER_TX
#define RADIO_TX_QUIET_MS 40000UL
#ifdef CONTROLLER_UK_TX
#define RADIO_TX_FREQUENCY_HZ 869525000UL
#else
#define RADIO_TX_FREQUENCY_HZ 868100000UL
#endif
bool radio_tx_profile_ready(void);
bool radio_tx_release(void);
#ifdef CONTROLLER_SCAN
/* The scanner supplies a mutable SPI frame with two reserved prefix bytes. */
bool radio_transmit(uint8_t *frame, uint8_t length);
#else
bool radio_transmit(const uint8_t *payload, uint8_t length);
#endif
#endif

#endif
