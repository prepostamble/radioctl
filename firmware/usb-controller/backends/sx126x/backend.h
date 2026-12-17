// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "scanner.h"
#if CTL_MAX_RX != RADIO_RX_MAX_PAYLOAD || CTL_HAS_TX != defined(CONTROLLER_TX)
#error Mismatched controller descriptor and backend
#endif
#if CTL_HAS_TX && CTL_MAX_TX != RADIO_TX_MAX_PAYLOAD
#error Incorrect TX limit
#endif

/* Start the nonblocking reset sequence with the live interlock sampled. */
#define backend_init scan_tick
#define backend_tick scan_tick
#define backend_enabled() platform_read(RADIO_ENABLED)
#define backend_busy() execution
#define backend_rx_valid() (in_length == 4)
#define backend_start execute_radio
#define backend_cancel cancel_radio
#define backend_state radio_state
#define backend_done execution_done
#define backend_observations execution_flags
#define backend_packet_pending scan_packet_pending
#define backend_packet_size scan_packet.length
#define backend_packet_byte(i) scan_packet.payload[i]
#define backend_packet_drop() (++execution_drops)
#define backend_tx_ready radio_tx_profile_ready
/* SPI WriteBuffer reuses the two header bytes preceding the payload. */
#define backend_send(data, size) radio_transmit((data) - 2, size)

static const FW_ROM uint32_t bandwidth_hz[] = {CTL_PHY_1_2_VALUES};
static const FW_ROM uint16_t bandwidth_half_khz[] = {CTL_BW_HALF_KHZ};
static uint32_t read32(FW_FAST uint8_t offset)
{
    const FW_INPUT uint8_t *p = request + offset;

    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static uint16_t read16(FW_FAST uint8_t offset)
{
    return request[offset] | ((uint16_t)request[offset + 1] << 8);
}

static bool upper_bytes_zero(FW_FAST uint8_t offset)
{
    return !(request[offset + 1] | request[offset + 2] | request[offset + 3]);
}

static bool backend_configure(bool acquire)
{
    if (in_length != (acquire ? 4 + CTL_PHY_1_SIZE + CTL_ARGS_5_SIZE : 4 + CTL_PHY_1_SIZE))
        return false;
    FW_PARAM uint32_t freq = read32(5);
    FW_PARAM uint32_t bandwidth = read32(9);
    const uint8_t sf = request[13], cr = request[17];
    const uint16_t preamble = read16(25);
    uint8_t bw = 0;
    FW_STORAGE struct scan_profile * FW_LOCAL target;

    if (request[4] != 1 || freq < CTL_PHY_1_1_MIN || freq > CTL_PHY_1_1_MAX ||
        sf < RADIO_SF_MIN || sf > RADIO_SF_MAX || cr < RADIO_CR_MIN || cr > RADIO_CR_MAX ||
        !upper_bytes_zero(13) || !upper_bytes_zero(17) || !upper_bytes_zero(21) ||
        !preamble || request[27] || request[28])
        return false;
    while (bandwidth != bandwidth_hz[bw]) {
        if (++bw == sizeof(bandwidth_hz) / sizeof(bandwidth_hz[0]))
            return false;
    }

    if (acquire) {
        const uint16_t hold = read16(29);
        const uint8_t symbols = request[33];
        if (!hold || hold > SCAN_MAX_ACQUIRE_MS || request[31] || request[32] ||
            !symbols || symbols > 16 || (symbols & (symbols - 1)) ||
            !upper_bytes_zero(33) || !upper_bytes_zero(37) || !upper_bytes_zero(41))
            return false;
        preserve_applied_profile(0);
        target = &scan_profiles[0];
        target->hold_ms = hold;
        target->symbols = symbols;
        target->peak = request[37];
        target->minimum = request[41];
    } else {
        preserve_applied_profile(SCAN_FIXED);
        target = &scan_profiles[SCAN_FIXED];
    }
    target->phy.frequency_hz = freq;
    target->phy.bandwidth_half_khz = bandwidth_half_khz[bw];
    target->phy.spreading_factor = sf;
    target->phy.coding_rate = cr;
    target->phy.sync_word = request[21];
    target->phy.preamble_symbols = preamble;
    return true;
}

static void append_config_word(FW_PARAM uint16_t value)
{
    append_word(value);
    append_word(0);
}

#define backend_effective() (platform_read(RADIO_ENABLED) && scan_ready && execution)
static void backend_encode_configuration(bool effective)
{
    const FW_STORAGE struct radio_profile * FW_FAST phy;
    uint8_t bw = 0;

    phy = (effective && scan_mode) ? &scan_profiles[0].phy : &scan_profiles[SCAN_FIXED].phy;
    while (bw < 3 && phy->bandwidth_half_khz != bandwidth_half_khz[bw])
        ++bw;
    append(1);                              /* LoRa, followed by the six u32 words. */
    append_long(phy->frequency_hz);
    append_long(bandwidth_hz[bw]);
    append_config_word(phy->spreading_factor);
    append_config_word(phy->coding_rate);
    append_config_word(phy->sync_word);
    append_config_word(phy->preamble_symbols);
}

static void backend_status(void)
{
    field(CTL_META_ENABLE_PIN, platform_read(RADIO_ENABLED));
    field16(CTL_META_DEVICE_ERRORS, scan_device_errors);
    field(CTL_META_DEVICE_DETAIL, scan_fault);
    field16(CTL_META_RECOVERIES, scan_recoveries);
    field16(CTL_META_DROPPED_PACKETS, execution_drops);
    field16(CTL_META_COALESCED_OBSERVATIONS, execution_coalesced);
}

static void backend_rssi(void)
{
    if (scan_rssi_valid) {
        reply(CTL_REPLY_OK);
        field16(CTL_META_RSSI_HALF_DBM, -(int16_t)scan_rssi);
    } else {
        reply(CTL_REPLY_BUSY);
    }
    scan_request_rssi();
}

static void backend_observation_metadata(void)
{
    field32(CTL_META_TICK_US, execution_tick);
    field(CTL_META_CONFIG_ID, active_config_id);
}

static void backend_packet_metadata(void)
{
    field32(CTL_META_TICK_US, packet_tick);
    field16(CTL_META_RSSI_HALF_DBM, packet_rssi_half);
    field(CTL_META_SNR_QUARTER_DB, packet_snr_quarter);
    field(CTL_META_CONFIG_ID, active_config_id);
    field(CTL_META_CRC_OK, 1);
    field16(CTL_META_SIGNAL_RSSI_HALF_DBM, packet_signal_half);
}

static void backend_completion_metadata(void)
{
    field(CTL_META_CONFIG_ID, active_config_id);
    if (execution_switch_us)
        field32(CTL_META_SWITCH_US, execution_switch_us);
    if (execution_cad_us)
        field32(CTL_META_CAD_US, execution_cad_us);
    if (execution_rx_ready_us)
        field32(CTL_META_RX_READY_US, execution_rx_ready_us);
    if (execution_occupied_us)
        field32(CTL_META_OCCUPIED_US, execution_occupied_us);
}

#ifdef CONTROLLER_UK_TX
static uint8_t tx_config_id;
#define backend_tx_snapshot() (tx_config_id = active_config_id)
#define backend_tx_metadata() field(CTL_META_CONFIG_ID, tx_config_id)
#endif
