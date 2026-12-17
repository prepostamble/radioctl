// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "platform.h"
#include "sx_bus.h"
#include "radio_rx.h"
#define SCAN_FLAG FW_BIT
#define SCAN_PROFILES 1
#define SCAN_FIXED SCAN_PROFILES
#define SCAN_MAX_ACQUIRE_MS CTL_ARGS_5_1_MAX
#define LO(value) ((uint8_t)(value))
#define HI(value) ((uint8_t)((value) >> 8))

struct scan_profile {
    struct radio_profile phy;
    uint16_t hold_ms;
    uint8_t symbols;
    uint8_t peak;
    uint8_t minimum;
};

struct scan_summary {
    uint16_t recoveries;
    uint16_t device_errors;
};

extern FW_STORAGE struct scan_profile scan_profiles[SCAN_PROFILES + 1];
extern FW_STORAGE struct radio_packet scan_packet;
extern FW_PARAM struct scan_summary scan_summary;
#define scan_device_errors scan_summary.device_errors
#define scan_recoveries scan_summary.recoveries
extern uint8_t scan_fault;
extern SCAN_FLAG scan_packet_pending;
extern SCAN_FLAG scan_mode;
extern SCAN_FLAG scan_ready;
extern SCAN_FLAG scan_enabled;

void scan_init(void);
void scan_tick(void);
void scan_request_rssi(void);
extern SCAN_FLAG scan_rssi_pending;
extern SCAN_FLAG scan_rssi_valid;
extern uint8_t scan_rssi;

#define CTL_IDLE CTL_STATE_IDLE
#define CTL_STARTING CTL_STATE_STARTING
#define CTL_RECEIVING CTL_STATE_RX
#define CTL_ACQUIRING CTL_STATE_ACQUIRING
#define CTL_DISABLED_STATE CTL_STATE_DISABLED
#define CTL_FAULT_STATE CTL_STATE_FAULT
extern uint8_t execution;
extern uint8_t execution_done;
extern uint16_t execution_flags;
extern FW_PARAM uint32_t execution_tick, execution_switch_us, execution_cad_us, execution_rx_ready_us;
extern FW_PARAM uint32_t execution_occupied_us;
extern FW_PARAM uint16_t execution_drops, execution_coalesced;
extern FW_PARAM uint32_t packet_tick;
extern FW_PARAM int16_t packet_rssi_half, packet_signal_half;
extern FW_PARAM int8_t packet_snr_quarter;
void execute_radio(uint8_t operation);
void preserve_applied_profile(uint8_t slot_index);
void cancel_radio(void);
uint8_t radio_state(void);
