// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <stdint.h>
#include <stdbool.h>

/* Statically linked multi-backend targets only. All callbacks run on one
 * cooperative executor. IRQ handlers only enqueue notifications. */
struct instance {
    uint8_t scope, count, group;
    uint16_t limit;
    void (*init)(void), (*tick)(void), (*disconnect)(void), (*shutdown)(void);
    bool (*owns)(uint8_t), (*busy)(void);
    void (*command)(uint16_t), (*event)(void), (*sent)(void);
    const uint8_t *header, *length;
    uint16_t (*payload_size)(void);
    uint8_t (*payload_byte)(uint16_t);
};
