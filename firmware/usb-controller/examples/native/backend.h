// SPDX-License-Identifier: GPL-2.0-only
#pragma once
/* No physical I/O. Memory is owned by this backend until fw_sent(). */
static bool enabled;
#define backend_init() (enabled = true)
#define backend_enabled() enabled
#define backend_status() ((void)0)

#if CTL_HAS_TX
static bool fail;
static uint32_t sum;
#define backend_tick() ((void)0)
#define backend_state() (enabled ? CTL_STATE_IDLE : CTL_STATE_DISABLED)
#define backend_tx_ready() true
static bool backend_send(const uint8_t *data, request_size_t length)
{
    sum = 0;
    while (length--)
        sum += *data++;
    return !fail;
}
#else
static bool running, backend_packet_pending;
static uint8_t backend_done = CTL_PENDING;
static uint8_t sample[CTL_MAX_RX];
static packet_size_t backend_packet_size;
#define backend_packet_byte(i) sample[i]
#define backend_packet_drop() ((void)0)
#define backend_busy() running
#define backend_rx_valid() (in_length == 4)
#define backend_completion_metadata() ((void)0)

#if CTL_HAS_RX
static uint64_t frequency;
#define backend_packet_metadata() field(CTL_META_CONFIG_ID, active_config_id)
#define run_state CTL_STATE_RX
#else
static uint32_t bitrate, sample_rate, start_ms, window_ms;
#define backend_packet_metadata() ((void)0)
#define run_state CTL_STATE_ACQUIRING
#endif

static uint8_t backend_state(void)
{
    return enabled ? (running ? run_state : CTL_STATE_IDLE) : CTL_STATE_DISABLED;
}

static uint32_t word(unsigned offset)
{
    return (uint32_t)request[offset] | (uint32_t)request[offset+1] << 8 |
           (uint32_t)request[offset+2] << 16 | (uint32_t)request[offset+3] << 24;
}

static bool backend_configure(bool one_shot)
{
#if CTL_HAS_RX
    if (one_shot || in_length != 13 || request[4] != 32)
        return false;
    uint64_t hz = word(5) | (uint64_t)word(9) << 32;
    if (hz != UINT64_C(6489600000) && hz != UINT64_C(7987200000))
        return false;
    frequency = hz;
#else
    if (in_length != (one_shot ? 13 : 9) || request[4] != 2)
        return false;
    uint32_t value = word(5);
    if (value != 4800 && value != 9600)
        return false;
    if (one_shot) {
        uint32_t ms = word(9);
        if (!ms || ms > 1000)
            return false;
        window_ms = ms;
        sample_rate = value;
    } else {
        bitrate = value;
    }
#endif
    return true;
}

#define backend_effective() running
static void backend_encode_configuration(bool effective)
{
    (void)effective;
#if CTL_HAS_RX
    append(32);
    append_long((uint32_t)frequency);
    append_long((uint32_t)(frequency >> 32));
#else
    append(2);
    append_long(effective ? sample_rate : bitrate);
#endif
}

static void backend_start(uint8_t operation)
{
    (void)operation;
    running = true;
    backend_done = CTL_PENDING;
#if CTL_HAS_ACQUIRE
    start_ms = now_ms;
#endif
}

static void finish(uint8_t result)
{
    running = false;
    backend_done = result;
}

static void backend_cancel(void)
{
    if (running)
        finish(CTL_CANCELLED);
}

static void backend_tick(void)
{
    if (running && !enabled)
        finish(CTL_DISABLED);
#if CTL_HAS_ACQUIRE
    if (running && now_ms - start_ms >= window_ms)
        finish(CTL_ACQUISITION_EXPIRED);
#endif
}

static void inject(void)
{
    if (!running || backend_packet_pending)
        return;
    for (unsigned i = 0; i < sizeof(sample); ++i)
        sample[i] = (uint8_t)i;
    backend_packet_size = sizeof(sample);
    backend_packet_pending = true;
#if CTL_HAS_ACQUIRE
    finish(CTL_FRAME);
#endif
}
#endif
