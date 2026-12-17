// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <stdint.h>
#include <stdbool.h>
#include "resources.h"

/* Private simulation controls, never exposed as ABI requests. */
struct peripheral {
    struct resource *bus, *antenna;
    bool enabled, failure, active, sending;
    uint32_t epoch, irq;
    uint8_t data[96], length;
};
extern struct peripheral ports[];
uint32_t platform_ms(void);
void budget_init(void);
unsigned pending_count(void), charged_ms(void);
bool budget_charge(uint32_t ms);
bool budget_ok(void);
void budget_settle(void);
