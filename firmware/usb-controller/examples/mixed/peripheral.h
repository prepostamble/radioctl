// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <string.h>
#define port ports[FW_SCOPE]
#define backend_enabled() (port.enabled)
#define backend_busy() (port.active)
#define backend_status() field16(CTL_META_RECOVERIES, recoveries)
#define backend_effective() (port.active && !port.failure && backend_enabled())
static uint16_t recoveries;
static bool fault;

static uint32_t word(unsigned at)
{
    const uint8_t *p = request + 4 + at;
    return p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static void stop(void)
{
    if (port.active)
        (void)release(port.antenna, FW_SCOPE);
    port.active = port.sending = false;
    port.irq = 0;
}

static void backend_init(void)
{
    stop();
    fault = port.failure;
}

#define backend_shutdown stop

static uint8_t backend_state(void)
{
    if (!backend_enabled())
        return CTL_STATE_DISABLED;
    if (fault || port.failure)
        return CTL_STATE_FAULT;
    if (port.sending)
        return CTL_STATE_TRANSMITTING;
    return port.active ? CTL_STATE_RX : CTL_STATE_IDLE;
}

/* The switch remains owned through RF-off. SPI is only owned during a
 * bounded register/FIFO transfer. No I/O takes place in an IRQ handler. */
static bool launch(const uint8_t *data, uint8_t size)
{
    if (!backend_enabled() || port.failure || port.epoch == UINT32_MAX ||
        !claim(port.antenna, FW_SCOPE))
        return false;
    if (!claim(port.bus, FW_SCOPE)) {
        (void)release(port.antenna, FW_SCOPE);
        return false;
    }
    ++port.epoch;
    port.irq = 0;
    port.active = true;
    port.sending = data != NULL;
    if (data)
        memcpy(port.data, data, size);
    port.length = size;
    (void)release(port.bus, FW_SCOPE);
    return true;
}

#if CTL_HAS_RX
static uint8_t backend_done = CTL_PENDING, backend_packet_size, packet[CTL_MAX_RX];
static bool backend_packet_pending;
#define backend_packet_byte(i) packet[i]
#define backend_packet_metadata() field(CTL_META_CONFIG_ID, active_config_id)
#define backend_completion_metadata() ((void)0)
#define backend_packet_drop() ((void)0)
#define backend_rx_valid() (in_length == 4)

static void backend_start(uint8_t op)
{
    (void)op;
    backend_done = launch(NULL, 0) ? CTL_PENDING : CTL_FAILED;
}

static void backend_cancel(void)
{
    if (port.active && !port.sending) {
        stop();
        backend_done = CTL_CANCELLED;
    }
}
#endif

static void backend_tick(void)
{
    if (fault && !port.failure)
        ++recoveries;
    fault = port.failure;
#if CTL_HAS_RX
    if (port.active && !port.sending) {
        if (fault || !backend_enabled()) {
            stop();
            backend_done = fault ? CTL_FAILED : CTL_DISABLED;
        } else if (!backend_packet_pending && port.irq == port.epoch && claim(port.bus, FW_SCOPE)) {
            if (port.length && port.length <= rx_limit()) {
                backend_packet_size = port.length;
                memcpy(packet, port.data, port.length);
                backend_packet_pending = true;
            }
            port.irq = 0;
            (void)release(port.bus, FW_SCOPE);
        }
    }
#endif
}

#if CTL_HAS_TX
#define backend_tx_ready() (configured && !port.active && !port.failure && \
                            !port.bus->owner && in_length - 4 <= tx_limit())
#define backend_tx_metadata() field(CTL_META_CONFIG_ID, fixed_config_id)
#ifdef FW_DEFERRED_TX
#define backend_tx_abort stop
static uint8_t backend_tx_poll(void)
{
    if (port.failure) {
        stop();
        return CTL_FAILED;
    }
    if (port.irq != port.epoch)
        return CTL_PENDING;
    stop();
    return CTL_SENT;
}
#endif
#endif
