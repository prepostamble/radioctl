// SPDX-License-Identifier: GPL-2.0-only
#pragma once

/* Framing and fairness for a non-blocking byte stream. */
#ifndef FW_STREAM_RX
#define FW_STREAM_RX CTL_MAX_RX
#endif
static const FW_ROM char hex[] = "0123456789abcdef";
static uint8_t high_nibble;
static FW_FAST uint8_t out_at;
#if FW_STREAM_RX
static FW_FAST packet_size_t payload_at;
#endif
static FW_BIT receiving, half_byte, ended;

#ifdef IO_ATOMIC_SLICE
static void emit_byte(uint8_t value)
{
    io_write(hex[value >> 4]);
    io_write(hex[value & 15]);
}

#else
static uint8_t emit_phase;
#endif

static void poll_command(void)
{
    uint8_t value;

    if (!io_available())
        return;
    value = io_read();
    if (value == '@') {
        receiving = true;
        half_byte = ended = false;
        in_length = 0;
    } else if (receiving && value == '\n') {
        receiving = false;
        if (!half_byte)
            fw_command();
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

#ifdef IO_ATOMIC_SLICE
static void emit(void)
{
    uint8_t remaining = 24;

    if (!out_at)
        io_write('@');
    while (out_at < out_length && remaining) {
        emit_byte(output[out_at++]);
        --remaining;
    }
#if FW_STREAM_RX
    while (packet_output && payload_at < backend_packet_size && remaining) {
        emit_byte(backend_packet_byte(payload_at++));
        --remaining;
    }
#endif
    if (out_at == out_length
#if FW_STREAM_RX
        && (!packet_output || payload_at == backend_packet_size)
#endif
        ) {
        io_write('\r');
        io_write('\n');
        out_at = 0;
#if FW_STREAM_RX
        payload_at = 0;
#endif
        fw_sent();
    }
}

#else
/* The cursor advances only on accepted characters. Even CR and LF can stall. */
enum { MARKER, HIGH_DIGIT, LOW_DIGIT, LINE_FEED };
static void emit(void)
{
    for (uint8_t remaining = 51; remaining; --remaining) {
        if (emit_phase == MARKER) {
            if (!io_try_write('@'))
                return;
            emit_phase = HIGH_DIGIT;
        } else if (emit_phase == LINE_FEED) {
            if (!io_try_write('\n'))
                return;
            out_at = emit_phase = 0;
#if FW_STREAM_RX
            payload_at = 0;
#endif
            fw_sent();
            return;
        } else {
            uint8_t byte;
            if (out_at < out_length)
                byte = output[out_at];
#if FW_STREAM_RX
            else if (packet_output && payload_at < backend_packet_size)
                byte = backend_packet_byte(payload_at);
#endif
            else {
                if (!io_try_write('\r'))
                    return;
                emit_phase = LINE_FEED;
                continue;
            }
            if (emit_phase == HIGH_DIGIT) {
                if (!io_try_write(hex[byte >> 4]))
                    return;
                emit_phase = LOW_DIGIT;
            } else {
                if (!io_try_write(hex[byte & 15]))
                    return;
                emit_phase = HIGH_DIGIT;
                if (out_at < out_length)
                    ++out_at;
#if FW_STREAM_RX
                else
                    ++payload_at;
#endif
            }
        }
    }
}
#endif

static void stream_poll(void)
{
    uint8_t bytes = 8;

    fw_tick();
    if (io_lost()) {
        receiving = false;
#ifndef IO_ATOMIC_SLICE
        emit_phase = 0;
#endif
        out_at = 0;
#if FW_STREAM_RX
        payload_at = 0;
#endif
        fw_disconnect();
        return;
    }
    if (io_busy())
        return;
    if (!out_length) {
        /* A partial request cannot block events. Bound work per radio tick. */
        while (bytes-- && !out_length && io_available())
            poll_command();
        if (!out_length)
            fw_event();
    }
    if (out_length)
        emit();
    io_flush();
}
