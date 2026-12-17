// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <string.h>
#define BACKEND_INSTANCED

struct mode {
    uint8_t wire[CTL_PHY_2_SIZE];
    uint8_t registers[3];
    uint16_t rx_max, tx_max;
};
static const struct mode modes[] = {MODE_ROWS};

struct packet_slot {
    uint8_t data[CTL_MAX_RX];
    packet_size_t size;
};

static struct {
    const struct mode *requested, *applied;
    struct packet_slot packets[2];
    bool running, pending, sending, fault;
    uint8_t head, count, done, sent_id;
    uint16_t drops;
    uint8_t payload[CTL_MAX_TX];
    request_size_t size;
} devices[FW_RADIOS];

#define dev devices[fw_index]
#define backend_enabled() platform_read(fw_index)
#define backend_done dev.done
#define backend_busy() (dev.running || dev.sending)
#define backend_effective() (backend_enabled() && dev.applied != NULL)
#define backend_rx_valid() (in_length == 4)
#define backend_status() field16(CTL_META_DROPPED_PACKETS, dev.drops)
#define backend_packet_pending dev.pending
#define front dev.packets[dev.head]
#define backend_packet_size front.size
#define backend_packet_byte(i) front.data[i]
#define backend_packet_metadata() field(CTL_META_CONFIG_ID, active_config_id)
#define backend_completion_metadata() ((void)0)
#define backend_tx_snapshot() (dev.sent_id = fixed_config_id)
#define backend_tx_metadata() field(CTL_META_CONFIG_ID, dev.sent_id)
#define backend_tx_ready() (dev.requested && !dev.fault && in_length - 4 <= dev.requested->tx_max)
#define backend_packet_release() release_packet()
#define backend_packet_drop() (++dev.drops)
#define backend_discard_queue() (dev.count = 0)

static void backend_init(void)
{
    memset(&dev, 0, sizeof dev);
    dev.done = CTL_PENDING;
    (void)platform_irq_take();
}

static void backend_shutdown(void)
{
    assert(!dev.sending);
    dev.running = false;
    dev.applied = NULL;
    (void)platform_irq_take();
}

static uint8_t backend_state(void)
{
    if (!backend_enabled())
        return CTL_STATE_DISABLED;
    if (dev.fault)
        return CTL_STATE_FAULT;
    if (dev.sending)
        return CTL_STATE_TRANSMITTING;
    return dev.running ? CTL_STATE_RX : CTL_STATE_IDLE;
}

static bool backend_configure(bool acquire)
{
    if (acquire || in_length != 4 + CTL_PHY_2_SIZE)
        return false;
    for (unsigned i = 0; i < sizeof modes / sizeof *modes; ++i)
        if (!memcmp(modes[i].wire, request + 4, CTL_PHY_2_SIZE)) {
            dev.requested = &modes[i];
            dev.applied = NULL;
            return true;
        }
    return false;
}

static void backend_encode_configuration(bool effective)
{
    const struct mode *mode = effective ? dev.applied : dev.requested;
    for (unsigned i = 0; i < CTL_PHY_2_SIZE; ++i)
        append(mode->wire[i]);
}

static bool apply_mode(void)
{
    uint8_t readback[3];
    platform_spi(dev.requested->registers, 3, readback, 3);
    return !memcmp(dev.requested->registers, readback, sizeof readback);
}

static bool activate(void)
{
    dev.fault = !apply_mode();
    dev.applied = dev.fault ? NULL : dev.requested;
    return !dev.fault;
}

static void backend_start(uint8_t op)
{
    assert(op == CTL_RX);
    dev.running = activate();
    dev.done = dev.running ? CTL_PENDING : CTL_FAILED;
}

static void backend_cancel(void)
{
    if (dev.running) {
        dev.running = false;
        dev.done = CTL_CANCELLED;
    }
}

static void backend_tick(void)
{
    if (!backend_enabled()) {
        dev.applied = NULL;
        if (dev.running) {
            dev.running = false;
            dev.done = CTL_DISABLED;
        }
    } else if (dev.fault && apply_mode()) {
        dev.fault = false; /* Recovery never replays a command. */
    }
}

static void release_packet(void)
{
    assert(dev.count);
    dev.head ^= 1;
    dev.pending = --dev.count != 0;
}

static void inject(unsigned i, unsigned length, unsigned seed)
{
    if (!devices[i].running)
        return;
    if (length > devices[i].applied->rx_max || devices[i].count == 2) {
        ++devices[i].drops;
        return;
    }
    struct packet_slot *packet = &devices[i].packets[(devices[i].head + devices[i].count) % 2];
    packet->size = length;
    for (unsigned j = 0; j < length; ++j)
        packet->data[j] = seed + j;
    ++devices[i].count;
    devices[i].pending = true;
}

static uint8_t backend_tx_start(const uint8_t *data, request_size_t size)
{
    (void)platform_irq_take(); /* Drain stale hardware before launch. */
    if (!activate())
        return CTL_FAILED;
    memcpy(dev.payload, data, size);
    dev.size = size;
    dev.sending = true;
    return CTL_PENDING;
}

static uint8_t backend_tx_poll(void)
{
    if (!platform_irq_take())
        return CTL_PENDING;
    dev.sending = false;
    return CTL_SENT;
}

static void backend_tx_abort(void)
{
    assert(dev.sending);
    dev.sending = false;
    dev.applied = NULL;
    (void)platform_irq_take();
}
