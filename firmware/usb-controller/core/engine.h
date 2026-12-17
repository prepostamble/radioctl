// SPDX-License-Identifier: GPL-2.0-only
#pragma once

/* One static instance per controller. Include after the platform definitions.
 * The selected backend is compiled in the same translation unit to preserve
 * address spaces and direct calls on small compilers. */
#include <stdint.h>
#include <stdbool.h>
#define RADIOCTL_DESCRIPTOR
#include "radioctl_abi.h"

#if CTL_MAX_REQUEST > 251
typedef uint16_t request_size_t;
#else
typedef uint8_t request_size_t;
#endif
#if CTL_MAX_RX > 255
typedef uint16_t packet_size_t;
#else
typedef uint8_t packet_size_t;
#endif
#define HAS_INPUT_OP (CTL_HAS_RX || CTL_HAS_ACQUIRE)
static FW_INPUT uint8_t request[4 + CTL_MAX_REQUEST];
#ifndef FW_OUTPUT_SIZE
#define FW_OUTPUT_SIZE 32
#endif
#if FW_OUTPUT_SIZE < 31 || FW_OUTPUT_SIZE > 255 || FW_OUTPUT_SIZE < CTL_READBACK_SIZE
#error Invalid header buffer size
#endif
static FW_OUTPUT uint8_t output[FW_OUTPUT_SIZE];
static FW_FAST request_size_t in_length;
static FW_FAST uint8_t out_length;
#if CTL_MAX_RX
static FW_BIT packet_output;
#endif
#if HAS_INPUT_OP
static uint8_t active_token, active_config_id;
#else
#define active_config_id fixed_config_id
#endif
#if CTL_HAS_CONFIGURE || CTL_HAS_ACQUIRE
static uint8_t next_config_id;
#endif
#if CTL_HAS_CONFIGURE
static uint8_t fixed_config_id;
static FW_BIT configured;
#else
#define configured true
#define fixed_config_id 0
#endif
#if CTL_HAS_TX
static uint8_t tx_token, tx_result;
#endif
#if CTL_UPGRADE_BYTES || CTL_ABI_MINOR == 2
static FW_BIT negotiated_v2;
#endif
typedef char identity_must_fit[(sizeof(CTL_IDENTITY) - 1 + 10 <= sizeof(output)) ? 1 : -1];

static void append(uint8_t value)
{
    FW_CHECK(out_length < sizeof(output));
    output[out_length++] = value;
}

static void append_word(FW_PARAM uint16_t value)
{
    append((uint8_t)value);
    append((uint8_t)(value >> 8));
}

static FW_HELPER void append_long(FW_PARAM uint32_t value)
{
    append_word((uint16_t)value);
    append_word((uint16_t)(value >> 16));
}

static FW_HELPER void field(FW_PARAM uint8_t id, FW_PARAM uint8_t value)
{
    append(id);
    append(1);
    append(value);
}

static FW_HELPER void field16(FW_PARAM uint8_t id, FW_PARAM uint16_t value)
{
    append(id);
    append(2);
    append_word(value);
}

static FW_HELPER void field32(FW_PARAM uint8_t id, FW_PARAM uint32_t value)
{
    append(id);
    append(4);
    append_long(value);
}

static void begin(uint8_t kind, FW_PARAM uint8_t token, FW_PARAM uint8_t code)
{
    output[0] = kind;
    output[1] = token;
    output[2] = code;
    out_length = 4;
}

static void reply(uint8_t status)
{
    output[3] = request[3];
    begin(CTL_REPLY, request[1], request[2]);
    append(status);
}

#include "backend.h"
#if CTL_HAS_TX
#include "policy.h"
#endif

#if CTL_HAS_READ_CONFIG
static void read_configuration(bool effective)
{
    reply(CTL_REPLY_OK);
    if (effective ? !backend_effective() : !configured) {
        append(0);
        return;
    }
    append(1);
    append(effective ? active_config_id : fixed_config_id);
    backend_encode_configuration(effective);
}
#endif

#if HAS_INPUT_OP
static void drop_orphan(void)
{
    if (backend_packet_pending) {
        backend_packet_drop();
        backend_packet_pending = false;
    }
}
#endif

static void fw_command(void)
{
    uint16_t at;
#define DESCRIPTOR_SIZE (sizeof(descriptor) - CTL_UPGRADE_BYTES)
#if CTL_HAS_TX_POLICY
    uint32_t defer_ms;
#endif
    uint8_t count;
    const FW_ROM char *identity;

    if (in_length < 4 || request[0] != CTL_REQUEST || !request[1])
        return;
    if (request[2] == CTL_HELLO && request[3] == 255 && (in_length == 5
#if CTL_UPGRADE_BYTES || CTL_ABI_MINOR == 2
            || (in_length == 6 && request[5] == 2)
#endif
            )) {
#if CTL_ABI_MINOR == 2
        if (in_length == 5 && request[4] == CTL_ABI_MAJOR) {
            reply(CTL_REPLY_UNSUPPORTED);
            field(CTL_HELLO_MINOR_DETAIL, 2);
            return;
        }
#endif
        reply(request[4] == CTL_ABI_MAJOR ? CTL_REPLY_OK : CTL_REPLY_UNSUPPORTED);
        if (request[4] == CTL_ABI_MAJOR) {
            append(CTL_ABI_MAJOR);
#if CTL_UPGRADE_BYTES || CTL_ABI_MINOR == 2
            negotiated_v2 = in_length == 6;
            append(negotiated_v2 ? 2 : CTL_ABI_MINOR);
#else
            append(CTL_ABI_MINOR);
#endif
            append(1);
            append(CTL_FW_MAJOR);
            append(CTL_FW_MINOR);
            for (identity = CTL_IDENTITY; *identity; ++identity)
                append(*identity);
        }
#if CTL_ABI_MINOR == 2
    } else if (!negotiated_v2) {
        reply(CTL_REPLY_UNSUPPORTED);
#endif
    } else if (request[3] != 0) {
        reply(CTL_REPLY_INVALID);
    } else if (request[2] == CTL_DESCRIPTOR && in_length == 6) {
        at = request[4] | ((uint16_t)request[5] << 8);
        if (at >= DESCRIPTOR_SIZE) {
            reply(CTL_REPLY_INVALID);
            return;
        }
        reply(CTL_REPLY_OK);
        append_word(DESCRIPTOR_SIZE);
        for (count = 24; count && at < DESCRIPTOR_SIZE; --count, ++at) {
#if CTL_UPGRADE_BYTES
            if (negotiated_v2 && at >= DESCRIPTOR_SIZE - CTL_UPGRADE_BYTES)
                append(descriptor[at + CTL_UPGRADE_BYTES]);
            else
#endif
                append(descriptor[at]);
        }

#if CTL_HAS_READ_CONFIG
    } else if (request[2] == CTL_READ_CONFIG && in_length == 5 && request[4] < 2) {
#if !(CTL_READBACK & 2)
        if (request[4])
            reply(CTL_REPLY_UNSUPPORTED);
        else
#endif
            read_configuration(request[4] != 0);
#endif
    } else if (request[2] == CTL_STATUS && in_length == 4) {
        reply(CTL_REPLY_OK);
        append(backend_state());
        backend_status();
#if CTL_HAS_RSSI
    } else if (request[2] == CTL_RSSI && in_length == 4) {
        backend_rssi();
#endif
#if CTL_HAS_CANCEL
    } else if (request[2] == CTL_CANCEL && in_length == 5) {
#if HAS_INPUT_OP
        if (active_token && request[4] == active_token) {
            backend_cancel();
            reply(CTL_REPLY_OK);
        } else
#endif
            reply(CTL_REPLY_INVALID);
#endif
#if CTL_HAS_TX
#if CTL_HAS_TX_POLICY
    } else if (request[2] == CTL_TX_POLICY) {
        uint32_t retry;
        if (in_length == 7 && request[4] == 1 && request[5] == 'L' && request[6] == 'R')
            policy_arm();
        else if (in_length != 5 || !request[4]
#if CTL_MAX_TX < 255
                 || request[4] > CTL_MAX_TX
#endif
                 ) {
            reply(CTL_REPLY_INVALID);
            return;
        }
        reply(CTL_REPLY_OK);
        retry = policy_wait();
        append(policy_flags());
        append_word(policy_used());
        append_long(retry);
        append(in_length == 5 ? policy_estimate(request[4]) : 0);
#endif
    } else if (request[2] == CTL_TX) {
        if (in_length < 5 || in_length > 4 + CTL_MAX_TX)
            reply(CTL_REPLY_INVALID);
        else if (!backend_enabled())
            reply(CTL_REPLY_DISABLED);
        else if (!backend_tx_ready())
            reply(CTL_REPLY_POLICY);
        else if (tx_token
#if HAS_INPUT_OP
                 || request[1] == active_token
#endif
                 )
            reply(CTL_REPLY_BUSY);
#if CTL_HAS_TX_POLICY
        else if ((defer_ms = policy_admit(in_length - 4)) != 0) {
            if (defer_ms == policy_closed)
                reply(CTL_REPLY_POLICY);
            else {
                reply(CTL_REPLY_WAIT);
                field32(4, defer_ms);
            }
        }
#else
        else if ((count = policy_admit(in_length - 4)) != CTL_REPLY_OK)
            reply(count);
#endif
        else {
            tx_token = request[1];
            tx_result = backend_send(request + 4, in_length - 4) ? CTL_SENT : CTL_FAILED;
#ifdef backend_tx_snapshot
            backend_tx_snapshot();
#endif
            policy_finish(in_length - 4, tx_result == CTL_SENT);
            /* The backend may use the two bytes before the payload as scratch. */
            output[3] = 0;
            begin(CTL_REPLY, tx_token, CTL_TX);
            append(CTL_REPLY_OK);
        }
#endif
#if CTL_HAS_CONFIGURE || HAS_INPUT_OP
    } else if ((CTL_HAS_CONFIGURE && request[2] == CTL_CONFIGURE) ||
               (CTL_HAS_RX && request[2] == CTL_RX) ||
               (CTL_HAS_ACQUIRE && request[2] == CTL_ACQUIRE)) {
        if (backend_busy()
#if HAS_INPUT_OP
            || active_token
#endif
            )
            reply(CTL_REPLY_BUSY);
#if CTL_HAS_CONFIGURE
        else if (request[2] == CTL_CONFIGURE) {
            if (!backend_configure(false))
                reply(CTL_REPLY_INVALID);
            else {
                configured = true;
                reply(CTL_REPLY_OK);
                fixed_config_id = ++next_config_id;
                append(fixed_config_id);
            }
        }
#endif
#if HAS_INPUT_OP
        else if (!backend_enabled()) {
            reply(CTL_REPLY_DISABLED);
        }
#if CTL_HAS_RX
        else if (request[2] == CTL_RX && (!configured || !backend_rx_valid())) {
            reply(CTL_REPLY_INVALID);
        }
#endif
#if CTL_HAS_ACQUIRE
        else if (request[2] == CTL_ACQUIRE && !backend_configure(true)) {
            reply(CTL_REPLY_INVALID);
        }
#endif
        else {
            /* A backend may finish draining a packet after disconnect.
             * Admission above requires the previous execution to be idle. */
            drop_orphan();
            active_token = request[1];
#if CTL_HAS_ACQUIRE
            active_config_id = request[2] == CTL_ACQUIRE ? ++next_config_id : fixed_config_id;
#else
            active_config_id = fixed_config_id;
#endif
            backend_start(request[2]);
            reply(CTL_REPLY_OK);
        }
#endif
#endif
    } else {
        reply(CTL_REPLY_UNSUPPORTED);
    }
}
#undef DESCRIPTOR_SIZE

static void fw_event(void)
{
    output[3] = 0;
#if HAS_INPUT_OP
#if CTL_HAS_OBSERVATIONS
    if (backend_observations && active_token) {
        begin(CTL_EVENT, active_token, CTL_EVENT_OBSERVATION);
        append_word(backend_observations);
        backend_observation_metadata();
        backend_observations = 0;
        return;
    }
#endif
    if (backend_packet_pending && active_token) {
        FW_CHECK(backend_packet_size <= CTL_MAX_RX);
        begin(CTL_EVENT, active_token, CTL_EVENT_PACKET);
        append_word(backend_packet_size);
        append(0);
        backend_packet_metadata();
        output[6] = out_length - 7;
        packet_output = true;
        return;
    }
    if (backend_done != CTL_PENDING && active_token) {
        begin(CTL_EVENT, active_token, CTL_EVENT_COMPLETE);
        active_token = 0;
        append(backend_done);
        backend_done = CTL_PENDING;
        backend_completion_metadata();
        return;
    }
#endif
#if CTL_HAS_TX
    if (tx_token) {
        begin(CTL_EVENT, tx_token, CTL_EVENT_COMPLETE);
        tx_token = 0;
        append(tx_result);
#ifdef backend_tx_metadata
        backend_tx_metadata();
#endif
    }
#endif
}

static void fw_sent(void)
{
#if CTL_MAX_RX
    if (packet_output)
        packet_output = backend_packet_pending = false;
#endif
    out_length = 0;
}

static void fw_disconnect(void)
{
#if HAS_INPUT_OP
    if (active_token)
        backend_cancel();
    drop_orphan();
    active_token = 0;
    packet_output = false;
#endif
#if CTL_UPGRADE_BYTES || CTL_ABI_MINOR == 2
    negotiated_v2 = false;
#endif
#if CTL_HAS_TX
    tx_token = 0;
#endif
    out_length = 0;
}

static void fw_init(void)
{
    platform_init();
    backend_init();
#if CTL_HAS_TX
    policy_init();
#endif
}
