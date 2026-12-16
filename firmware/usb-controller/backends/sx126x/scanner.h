// SPDX-License-Identifier: GPL-2.0-only
#ifndef CONTROLLER_SCANNER_H
#define CONTROLLER_SCANNER_H

#ifndef __SDCC
#define __xdata
#define __code
#define __data
#define __idata
#define __pdata
#define SCAN_FLAG bool
#else
#define SCAN_FLAG __bit
#endif

#include "radio_rx.h"

#ifdef CONTROLLER_RADIOCTL
#define SCAN_PROFILES 1
#else
#define SCAN_PROFILES 3
#endif
#define SCAN_ORDER_MAX 8
#define SCAN_FIXED SCAN_PROFILES
#define SCAN_MAX_DWELL_MS 10000
#define SCAN_MAX_ACQUIRE_MS 60000
#define LO(value) ((uint8_t)(value))
#define HI(value) ((uint8_t)((value) >> 8))

struct scan_profile {
    struct radio_profile phy;
#ifndef CONTROLLER_RADIOCTL
    uint16_t dwell_ms;
#endif
    uint16_t hold_ms;
    uint8_t symbols;
    uint8_t peak;
    uint8_t minimum;
};

struct controller_caps {
    uint8_t usb_major, usb_minor, firmware_major, firmware_minor;
    uint32_t minimum_hz, maximum_hz;
    uint8_t modulations, bandwidths, minimum_sf, maximum_sf, coding_rates;
    uint16_t max_preamble, max_dwell_ms, max_acquire_ms;
    uint8_t slots, order, max_rx, max_tx, features;
};

enum {
    SCAN_ATTEMPTS, SCAN_DETECTED, SCAN_PACKETS, SCAN_EMPTY, SCAN_PREAMBLE,
    SCAN_HEADER, SCAN_BAD_HEADER, SCAN_BAD_CRC, SCAN_TIMEOUTS, SCAN_DROPS,
    SCAN_COUNTERS,
};

struct scan_stats {
    uint32_t switch_us;
    uint32_t cad_us;
    uint32_t gap_us;
    uint32_t rx_ready_us;
    uint32_t occupied_us;
    uint16_t count[SCAN_COUNTERS];
};

struct scan_summary {
#ifndef CONTROLLER_RADIOCTL
    uint32_t cycle_us;
#endif
    uint16_t recoveries;
    uint16_t device_errors;
};

extern __xdata struct scan_profile scan_profiles[SCAN_PROFILES + 1];
extern __pdata uint8_t scan_order[SCAN_ORDER_MAX];
extern const __code uint8_t scan_slot_bits[SCAN_PROFILES];
extern __pdata uint8_t scan_order_length;
extern __pdata uint8_t scan_allowed;
extern __xdata struct scan_stats scan_stats[SCAN_PROFILES + 1];
extern __xdata struct radio_packet scan_packet;
extern __pdata struct scan_summary scan_summary;
#define scan_cycle_us scan_summary.cycle_us
#define scan_device_errors scan_summary.device_errors
#define scan_recoveries scan_summary.recoveries
extern uint8_t scan_fault;
#ifndef CONTROLLER_RADIOCTL
extern uint8_t scan_packet_slot;
#endif
extern SCAN_FLAG scan_packet_pending;
extern SCAN_FLAG scan_mode;
extern SCAN_FLAG scan_ready;
extern SCAN_FLAG scan_enabled;

#ifndef CONTROLLER_RADIOCTL
void scan_init(void);
bool scan_set_mode(bool enabled);
void scan_profile_changed(uint8_t slot);
void scan_set_order(const __idata char *order, uint8_t length);
bool scan_toggle_profile(uint8_t slot, bool enabled);
#endif
void scan_tick(void);
void scan_request_rssi(void);
extern SCAN_FLAG scan_rssi_pending;
extern SCAN_FLAG scan_rssi_valid;
extern uint8_t scan_rssi;

#ifdef CONTROLLER_RADIOCTL
#include "radioctl_abi.h"
#define CTL_IDLE CTL_STATE_IDLE
#define CTL_STARTING CTL_STATE_STARTING
#define CTL_RECEIVING CTL_STATE_RX
#define CTL_ACQUIRING CTL_STATE_ACQUIRING
#define CTL_DISABLED_STATE CTL_STATE_DISABLED
#define CTL_FAULT_STATE CTL_STATE_FAULT
extern uint8_t execution;
extern uint8_t execution_done;
extern uint16_t execution_flags;
extern __pdata uint32_t execution_tick, execution_switch_us, execution_cad_us, execution_rx_ready_us;
extern __pdata uint32_t execution_occupied_us;
extern __pdata uint16_t execution_drops, execution_coalesced;
extern __pdata uint32_t packet_tick;
extern __pdata int16_t packet_rssi_half, packet_signal_half;
extern __pdata int8_t packet_snr_quarter;
void execute_radio(uint8_t operation);
void preserve_applied_profile(uint8_t slot_index);
void cancel_radio(void);
uint8_t radio_state(void);
#endif

/* The board layer and the simulated radio implement this interface. */
uint32_t scan_io_now(void);
#ifdef __SDCC
#include "board.h"
#define scan_io_enabled() (RADIO_ENABLED)
#define scan_io_busy() (RADIO_BUSY)
#define scan_io_reset(value) (RADIO_NRESET = (value))
#define scan_io_rxen(value) (RADIO_RXEN = (value))
#define scan_io_now() micros()
#define scan_io_spi board_radio_exchange
#else
bool scan_io_enabled(void);
bool scan_io_busy(void);
void scan_io_reset(bool released);
void scan_io_rxen(bool enabled);
void scan_io_spi(const uint8_t *frame, uint8_t sent, uint8_t *reply, uint8_t received);
#endif
bool scan_io_irq(void);

#endif
