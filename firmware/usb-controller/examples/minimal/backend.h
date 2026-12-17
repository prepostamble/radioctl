// SPDX-License-Identifier: GPL-2.0-only
#pragma once
/* A one-byte mailbox. No SPI, scan engine, measurement or transmitter. */
static uint8_t state = CTL_STATE_IDLE;
static uint8_t backend_done = CTL_PENDING;
static bool backend_packet_pending;
static uint8_t mailbox;

#define backend_init() (state = CTL_STATE_IDLE)
#define backend_enabled() true
#define backend_busy() (state != CTL_STATE_IDLE)
#define backend_state() state
#define backend_status() ((void)0)
#define backend_rx_valid() (in_length == 4)
#define backend_packet_size 1
#define backend_packet_byte(i) mailbox
#define backend_packet_drop() ((void)0)
#define backend_packet_metadata() ((void)0)
#define backend_completion_metadata() ((void)0)

static void backend_start(uint8_t operation)
{
    assert(operation == CTL_RX);
    state = CTL_STATE_RX;
    backend_done = CTL_PENDING;
}

static void backend_cancel(void)
{
    state = CTL_STATE_IDLE;
    backend_done = CTL_CANCELLED;
}
