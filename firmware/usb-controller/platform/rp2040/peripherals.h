// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "hardware/spi.h"
#include "resources.h"

struct rp_bus {
    spi_inst_t *spi;
    struct resource lock;
    uint32_t baud;
    bool failed;
};
struct rp_device {
    struct rp_bus *bus;
    uint8_t scope, cs, irq;
};

void rp_output(unsigned pin, bool value);
void rp_setup(struct rp_bus *, unsigned clk, unsigned mosi, unsigned miso);
void rp_route(const struct rp_device *, uint32_t edges);
bool rp_take(const struct rp_device *);
bool rp_exchange(const struct rp_device *, const uint8_t *, uint8_t *, size_t, uint32_t);
