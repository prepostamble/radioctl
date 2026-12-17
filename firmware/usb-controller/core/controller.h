// SPDX-License-Identifier: GPL-2.0-only
#pragma once
/* Include once with platform, ABI constants, instances[] and FW_FRAME_MAX.
 * One request scratch area and one pinned output at a time. */
#include <stddef.h>
#include "instance.h"
#define INSTANCE_COUNT (sizeof instances / sizeof *instances)
#if FW_FRAME_MAX > 65531 || FW_FRAME_MAX < 2
#error Unsupported request size
#endif
typedef uint16_t packet_size_t;
uint8_t request[4 + FW_FRAME_MAX];
bool negotiated_v2;
static uint16_t in_length, payload_length;
static uint8_t out_length, next_radio;
static const struct instance *owner;
static const uint8_t *output;
static uint8_t rejection[5];
#define FW_STREAM_RX 1
#define packet_output (payload_length != 0)
#define backend_packet_size payload_length
#define backend_packet_byte(i) owner->payload_byte(i)

static bool controller_init(void)
{
    platform_init();
    for (unsigned i = 0; i < INSTANCE_COUNT; ++i)
        if (!instances[i] || instances[i]->scope != i || instances[i]->count != INSTANCE_COUNT ||
            instances[i]->limit > FW_FRAME_MAX)
            return false;
    for (unsigned i = 0; i < INSTANCE_COUNT; ++i)
        instances[i]->init();
    return true;
}

static void fw_tick(void)
{
    for (unsigned i = 0; i < INSTANCE_COUNT; ++i)
        instances[i]->tick();
}

static void select_output(const struct instance *p)
{
    owner = p;
    output = p->header;
    out_length = *p->length;
    payload_length = p->payload_size ? p->payload_size() : 0;
}

static void reject(uint8_t status)
{
    rejection[0] = CTL_REPLY;
    for (unsigned i = 1; i < 4; ++i)
        rejection[i] = request[i];
    rejection[4] = status;
    output = rejection;
    out_length = sizeof rejection;
}

static void fw_command(void)
{
    if (in_length < 4 || request[0] != CTL_REQUEST || !request[1])
        return;
    uint8_t scope = request[3], op = request[2];
    if (scope == 255 && op == CTL_HELLO)
        scope = 0;
    if (scope >= INSTANCE_COUNT) {
        reject(CTL_REPLY_INVALID);
        return;
    }
    const struct instance *p = instances[scope];
    for (unsigned i = 0; i < INSTANCE_COUNT; ++i) {
        const struct instance *peer = instances[i];
        if (peer->owns(request[1]) ||
            (peer != p && p->group && peer->group == p->group && peer->busy() &&
             (op == CTL_RX || op == CTL_ACQUIRE || op == CTL_TX || op == CTL_CONFIGURE))) {
            reject(CTL_REPLY_BUSY);
            return;
        }
    }
    p->command(in_length);
    select_output(p);
}

static void fw_event(void)
{
    for (unsigned i = 0; i < INSTANCE_COUNT; ++i) {
        const struct instance *p = instances[next_radio];
        next_radio = (next_radio + 1) % INSTANCE_COUNT;
        p->event();
        if (*p->length) {
            select_output(p);
            return;
        }
    }
}

static void fw_sent(void)
{
    if (owner)
        owner->sent();
    owner = NULL;
    out_length = payload_length = 0;
}

static void fw_disconnect(void)
{
    for (unsigned i = 0; i < INSTANCE_COUNT; ++i)
        instances[i]->disconnect();
    owner = NULL;
    next_radio = out_length = payload_length = 0;
}

static inline void fw_shutdown(void)
{
    for (unsigned i = 0; i < INSTANCE_COUNT; ++i)
        instances[i]->shutdown();
}
