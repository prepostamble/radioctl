// SPDX-License-Identifier: GPL-2.0-only
#include "board.h"
#define RADIOCTL_DESCRIPTOR
#include "scanner.h"
#ifdef CONTROLLER_UK_TX
#include "tx_policy.h"
#if !defined(CONTROLLER_TX) || CTL_TX_HZ != RADIO_TX_FREQUENCY_HZ || \
    CTL_TX_BOOT_MS != TX_QUARANTINE_MS || CTL_TX_LIMIT_UNITS != TX_LIMIT_UNITS || CTL_TX_RESERVE_UNITS != TX_RESERVE_UNITS
#error UK firmware and descriptor must agree on the enforced TX policy
#endif
#endif

extern volatile __bit UpPoint2BusyFlag, scan_dio1_seen;

static __idata uint8_t request[46];
static __xdata uint8_t output[32];
static __data uint8_t in_length, out_length, out_at, payload_at;
static const __code uint32_t bandwidth_hz[] = {62500UL, 125000UL, 250000UL, 500000UL};
static const __code uint16_t bandwidth_half_khz[] = {125, 250, 500, 1000};
static uint8_t high_nibble;
static __bit receiving, half_byte, ended, packet_output;
#ifdef CONTROLLER_TX
static uint8_t active_token, tx_token, tx_result, next_config_id, fixed_config_id, active_config_id;
#ifdef CONTROLLER_UK_TX
static __bit negotiated_v2;
static uint8_t tx_config_id;
#else
static __pdata uint32_t quiet_since;
#endif
#else
static uint8_t active_token, next_config_id, fixed_config_id, active_config_id;
#endif
static __bit configured;
static const __code char hex[] = "0123456789abcdef";

bool scan_io_irq(void)
{
    if (scan_dio1_seen) {
        scan_dio1_seen = 0;
        return true;
    }
    return RADIO_DIO1;
}

static void emit_byte(uint8_t value)
{
    USBSerial_write(hex[value >> 4]);
    USBSerial_write(hex[value & 15]);
}

static void append(uint8_t value)
{
    output[out_length++] = value;
}

static void append_word(__pdata uint16_t value)
{
    append(LO(value));
    append(HI(value));
}

static void append_long(__pdata uint32_t value)
{
    append_word((uint16_t)value);
    append_word((uint16_t)(value >> 16));
}

static void field(__pdata uint8_t id, __pdata uint8_t value)
{
    append(id);
    append(1);
    append(value);
}

static void field16(__pdata uint8_t id, __pdata uint16_t value)
{
    append(id);
    append(2);
    append_word(value);
}

static void field32(__pdata uint8_t id, __pdata uint32_t value)
{
    append(id);
    append(4);
    append_long(value);
}

static void begin(uint8_t kind, __pdata uint8_t token, __pdata uint8_t code)
{
    output[0] = kind;
    output[1] = token;
    output[2] = code;
    out_at = 0;
    out_length = 4;
}

static void reply(uint8_t status)
{
    output[3] = request[3];
    begin(CTL_REPLY, request[1], request[2]);
    append(status);
}

static uint32_t read32(__data uint8_t offset)
{
    const __idata uint8_t *p = request + offset;

    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static uint16_t read16(__data uint8_t offset)
{
    return request[offset] | ((uint16_t)request[offset + 1] << 8);
}

static bool upper_bytes_zero(__data uint8_t offset)
{
    return !(request[offset + 1] | request[offset + 2] | request[offset + 3]);
}

static bool configuration(bool acquire)
{
    __pdata uint32_t freq = read32(5);
    __pdata uint32_t bandwidth = read32(9);
    const uint8_t sf = request[13], cr = request[17];
    const uint16_t preamble = read16(25);
    uint8_t bw = 0;
    __xdata struct scan_profile * __data target;

    if (request[4] != 1 || freq < CTL_RX_MIN_HZ || freq > CTL_RX_MAX_HZ ||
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

static void append_config_word(__pdata uint16_t value)
{
    append_word(value);
    append_word(0);
}

static void read_configuration(void)
{
    bool effective = request[4] != 0;
    const __xdata struct radio_profile * __data phy;
    uint8_t bw = 0;

    reply(CTL_REPLY_OK);
    if (effective ? (!RADIO_ENABLED || !scan_ready || !execution) : !configured) {
        append(0);
        return;
    }
    phy = (effective && scan_mode) ? &scan_profiles[0].phy : &scan_profiles[SCAN_FIXED].phy;
    while (bw < 3 && phy->bandwidth_half_khz != bandwidth_half_khz[bw])
        ++bw;
    append(1);
    append(effective ? active_config_id : fixed_config_id);
    append(1);                              /* LoRa, followed by the six u32 words. */
    append_long(phy->frequency_hz);
    append_long(bandwidth_hz[bw]);
    append_config_word(phy->spreading_factor);
    append_config_word(phy->coding_rate);
    append_config_word(phy->sync_word);
    append_config_word(phy->preamble_symbols);
}

static void command(void)
{
    uint16_t at;
#ifdef CONTROLLER_UK_TX
    uint16_t descriptor_size;
    uint32_t defer_ms;
#else
#define descriptor_size sizeof(descriptor)
#endif
    uint8_t count;
    const __code char *identity;

    if (in_length < 4 || request[0] != CTL_REQUEST || !request[1])
        return;
    if (request[2] == CTL_HELLO && request[3] == 255 && (in_length == 5
#ifdef CONTROLLER_UK_TX
            || (in_length == 6 && request[5] == 2)
#endif
            )) {
        reply(request[4] == CTL_ABI_MAJOR ? CTL_REPLY_OK : CTL_REPLY_UNSUPPORTED);
        if (request[4] == CTL_ABI_MAJOR) {
#ifdef CONTROLLER_UK_TX
            negotiated_v2 = in_length == 6;
            append(CTL_ABI_MAJOR); append(negotiated_v2 ? 2 : CTL_ABI_MINOR);
            append(1); append(2); append(4);
#else
            append(CTL_ABI_MAJOR); append(CTL_ABI_MINOR); append(1); append(2); append(4);
#endif
            for (identity = CTL_IDENTITY; *identity; ++identity)
                append(*identity);
        }
    } else if (request[3] != 0) {
        reply(CTL_REPLY_INVALID);
    } else if (request[2] == CTL_DESCRIPTOR && in_length == 6) {
        at = request[4] | ((uint16_t)request[5] << 8);
#ifdef CONTROLLER_UK_TX
        descriptor_size = sizeof(descriptor) - (negotiated_v2 ? CTL_UPGRADE_BYTES : 0);
#endif
        if (at >= descriptor_size) {
            reply(CTL_REPLY_INVALID);
            return;
        }
        reply(CTL_REPLY_OK);
        append_word(descriptor_size);
        for (count = 24; count && at < descriptor_size; --count)
            append(descriptor[at++]);
    } else if (request[2] == CTL_READ_CONFIG && in_length == 5 && request[4] < 2) {
        read_configuration();
    } else if (request[2] == CTL_STATUS && in_length == 4) {
        reply(CTL_REPLY_OK);
        append(radio_state());
        field(CTL_META_ENABLE_PIN, RADIO_ENABLED);
        field16(CTL_META_DEVICE_ERRORS, scan_device_errors);
        field(CTL_META_DEVICE_DETAIL, scan_fault);
        field16(CTL_META_RECOVERIES, scan_recoveries);
        field16(CTL_META_DROPPED_PACKETS, execution_drops);
        field16(CTL_META_COALESCED_OBSERVATIONS, execution_coalesced);
    } else if (request[2] == CTL_RSSI && in_length == 4) {
        if (scan_rssi_valid) {
            reply(CTL_REPLY_OK);
            field16(CTL_META_RSSI_HALF_DBM, -(int16_t)scan_rssi);
            scan_request_rssi();
        } else {
            scan_request_rssi();
            reply(CTL_REPLY_BUSY);
        }
    } else if (request[2] == CTL_CANCEL && in_length == 5) {
        if (active_token && request[4] == active_token) {
            cancel_radio();
            reply(CTL_REPLY_OK);
        } else {
            reply(CTL_REPLY_INVALID);
        }
#ifdef CONTROLLER_TX
#ifdef CONTROLLER_UK_TX
    } else if (request[2] == CTL_TX_POLICY) {
        uint32_t retry;
        if (in_length == 7 && request[4] == 1 && request[5] == 'L' && request[6] == 'R')
            tx_policy_arm();
        else if (in_length != 5 || !request[4] || request[4] > RADIO_TX_MAX_PAYLOAD) {
            reply(CTL_REPLY_INVALID);
            return;
        }
        reply(CTL_REPLY_OK);
        retry = tx_policy_wait(millis());
        append(tx_policy_flags());
        append_word(tx_policy_used());
        append_long(retry);
        append(in_length == 5 ? tx_policy_estimate(request[4]) : 0);
#endif
    } else if (request[2] == CTL_TX) {
        if (in_length < 5 || in_length > 4 + RADIO_TX_MAX_PAYLOAD)
            reply(CTL_REPLY_INVALID);
        else if (!RADIO_ENABLED)
            reply(CTL_REPLY_DISABLED);
        else if (!radio_tx_profile_ready())
            reply(CTL_REPLY_POLICY);
#ifdef CONTROLLER_UK_TX
        else if (tx_token || request[1] == active_token)
            reply(CTL_REPLY_BUSY);
        else if ((defer_ms = tx_policy_admit(millis())) != 0) {
            if (defer_ms == TX_POLICY_CLOSED)
                reply(CTL_REPLY_POLICY);
            else {
                reply(CTL_REPLY_WAIT);
                field32(4, defer_ms);
            }
        }
#else
        else if ((uint32_t)(millis() - quiet_since) < RADIO_TX_QUIET_MS)
            reply(CTL_REPLY_WAIT);
#endif
        else {
            tx_token = request[1];
            /* The SPI helper reserves two prefix bytes and writes no payload copy. */
            tx_result = radio_transmit(request + 2, in_length - 4) ? CTL_SENT : CTL_FAILED;
#ifdef CONTROLLER_UK_TX
            tx_config_id = active_config_id;
            tx_policy_finish(millis(), in_length - 4, tx_result == CTL_SENT);
#else
            quiet_since = millis();
#endif
            /* The SPI helper used the opcode and radio header as scratch. */
            output[3] = 0;
            begin(CTL_REPLY, tx_token, CTL_TX);
            append(CTL_REPLY_OK);
        }
#endif
    } else if (request[2] == CTL_CONFIGURE || request[2] == CTL_RX || request[2] == CTL_ACQUIRE) {
        if (execution || active_token)
            reply(CTL_REPLY_BUSY);
        else if (request[2] == CTL_CONFIGURE) {
            if (in_length != 29 || !configuration(false))
                reply(CTL_REPLY_INVALID);
            else {
                configured = true;
                reply(CTL_REPLY_OK);
                fixed_config_id = ++next_config_id;
                append(fixed_config_id);
            }
        } else if (!RADIO_ENABLED) {
            reply(CTL_REPLY_DISABLED);
        } else if ((request[2] == CTL_RX && (in_length != 4 || !configured)) ||
                   (request[2] == CTL_ACQUIRE && (in_length != 45 || !configuration(true)))) {
            reply(CTL_REPLY_INVALID);
        } else {
            active_token = request[1];
            active_config_id = request[2] == CTL_ACQUIRE ? ++next_config_id : fixed_config_id;
            execute_radio(request[2]);
            reply(CTL_REPLY_OK);
        }
    } else {
        reply(CTL_REPLY_UNSUPPORTED);
    }
}
#ifndef CONTROLLER_UK_TX
#undef descriptor_size
#endif

static void poll_command(void)
{
    uint8_t value;

    if (!USBSerial_available())
        return;
    value = USBSerial_read();
    if (value == '@') {
        receiving = true;
        half_byte = ended = false;
        in_length = 0;
    } else if (receiving && value == '\n') {
        receiving = false;
        if (!half_byte)
            command();
    } else if (receiving && !ended && value == '\r') {
        ended = true;
    } else if (receiving) {
        if (value >= '0' && value <= '9')
            value -= '0';
        else if ((value | 32) >= 'a' && (value | 32) <= 'f')
            value = (value | 32) - 'a' + 10;
        else
            value = 255;
        if (value == 255 || ended || in_length == sizeof(request))
            receiving = false;
        else if (half_byte)
            request[in_length++] = high_nibble | value;
        else
            high_nibble = value << 4;
        half_byte = !half_byte;
    }
}

static void emit(void)
{
    uint8_t remaining = 24;

    if (!out_at)
        USBSerial_write('@');
    while (out_at < out_length && remaining) {
        emit_byte(output[out_at++]);
        --remaining;
    }
    while (packet_output && payload_at < scan_packet.length && remaining) {
        emit_byte(scan_packet.payload[payload_at++]);
        --remaining;
    }
    if (out_at == out_length && (!packet_output || payload_at == scan_packet.length)) {
        USBSerial_write('\r');
        USBSerial_write('\n');
        if (packet_output)
            packet_output = scan_packet_pending = false;
        out_length = 0;
    }
}

static void event(void)
{
    uint8_t scan_result;

    output[3] = 0;

    if (execution_flags && active_token) {
        begin(CTL_EVENT, active_token, CTL_EVENT_OBSERVATION);
        append_word(execution_flags);
        field32(CTL_META_TICK_US, execution_tick);
        field(CTL_META_CONFIG_ID, active_config_id);
        execution_flags = 0;
    } else if (scan_packet_pending && active_token) {
        begin(CTL_EVENT, active_token, CTL_EVENT_PACKET);
        append_word(scan_packet.length);
        append(23);  /* The six metadata records below. */
        field32(CTL_META_TICK_US, packet_tick);
        field16(CTL_META_RSSI_HALF_DBM, packet_rssi_half);
        field(CTL_META_SNR_QUARTER_DB, packet_snr_quarter);
        field(CTL_META_CONFIG_ID, active_config_id);
        field(CTL_META_CRC_OK, 1);
        field16(CTL_META_SIGNAL_RSSI_HALF_DBM, packet_signal_half);
        payload_at = 0;
        packet_output = true;
    } else if (execution_done != CTL_PENDING && active_token) {
        scan_result = execution_done;
        execution_done = CTL_PENDING;
        begin(CTL_EVENT, active_token, CTL_EVENT_COMPLETE);
        active_token = 0;
        append(scan_result);
        field(CTL_META_CONFIG_ID, active_config_id);
        if (execution_switch_us)
            field32(CTL_META_SWITCH_US, execution_switch_us);
        if (execution_cad_us)
            field32(CTL_META_CAD_US, execution_cad_us);
        if (execution_rx_ready_us)
            field32(CTL_META_RX_READY_US, execution_rx_ready_us);
        if (execution_occupied_us)
            field32(CTL_META_OCCUPIED_US, execution_occupied_us);
#ifdef CONTROLLER_TX
    } else if (tx_token) {
        begin(CTL_EVENT, tx_token, CTL_EVENT_COMPLETE);
        tx_token = 0;
        append(tx_result);
#ifdef CONTROLLER_UK_TX
        field(CTL_META_CONFIG_ID, tx_config_id);
#endif
#endif
    }
}

void setup(void)
{
    board_init_radio_pins();
#ifdef CONTROLLER_TX
#ifdef CONTROLLER_UK_TX
    tx_policy_init(millis());
#else
    quiet_since = millis();
#endif
#endif
}

void loop(void)
{
    uint8_t bytes = 8;

    scan_tick();
    if (!USBSerial() || radioctl_usb_session_lost()) {
        if (active_token)
            cancel_radio();
        if (scan_packet_pending)
            ++execution_drops;
#ifdef CONTROLLER_TX
#ifdef CONTROLLER_UK_TX
        negotiated_v2 = false;
#endif
        active_token = tx_token = out_length = 0;
#else
        active_token = out_length = 0;
#endif
        receiving = packet_output = scan_packet_pending = false;
        return;
    }
    if (UpPoint2BusyFlag)
        return;
    if (!out_length) {
        /* Bound work between radio ticks even if the host fills CDC OUT. */
        while (bytes-- && !out_length && USBSerial_available())
            poll_command();
        /* RX output owns a different buffer. An incomplete command must
         * not block a queued packet or terminal event. */
        if (!out_length)
            event();
    }
    if (out_length)
        emit();
    USBSerial_flush();
}
