// SPDX-License-Identifier: GPL-2.0-only
#pragma once
/* One TU per backend. FW_ENDPOINT names the exported instance. */
#include "instance.h"
#define FW_MANAGED_SHUTDOWN
#include "engine.h"

static bool owns(uint8_t token)
{
    (void)token;
#if HAS_INPUT_OP
    if (active_token && (!token || token == active_token))
        return true;
#endif
#if CTL_HAS_TX
    if (tx_token && (!token || token == tx_token))
        return true;
#endif
    return false;
}

static bool occupied(void)
{
    /* A cancelled receiver can still be draining after session loss. */
    return owns(0) || backend_busy();
}

static void dispatch(uint16_t length)
{
    if (length > 4 + CTL_MAX_REQUEST)
        reply(CTL_REPLY_INVALID);
    else {
        in_length = length;
        fw_command();
    }
}

#if CTL_MAX_RX
static uint16_t payload_size(void)
{
    return packet_output ? backend_packet_size : 0;
}

static uint8_t payload_byte(uint16_t index)
{
    return backend_packet_byte(index);
}
#endif

const struct instance FW_ENDPOINT = {
    FW_SCOPE, FW_COUNT, CTL_RESOURCE_GROUP, CTL_MAX_REQUEST,
    fw_init, fw_tick, fw_disconnect, fw_shutdown, owns, occupied,
    dispatch, fw_event, fw_sent, output, &out_length,
#if CTL_MAX_RX
    payload_size, payload_byte
#else
    0, 0
#endif
};
