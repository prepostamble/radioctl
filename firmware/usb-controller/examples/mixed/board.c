// SPDX-License-Identifier: GPL-2.0-only
#include "model.h"
#include "registry.h"
static struct resource buses[2], paths[3];
/* 0 and 1 share only the SPI peripheral. 1 and 2 share the switch.
 * 3 can operate concurrently even when bus 0 is unavailable. */
struct peripheral ports[] = {
    {.bus = &buses[0], .antenna = &paths[0]},
    {.bus = &buses[0], .antenna = &paths[1]},
    {.bus = &buses[1], .antenna = &paths[1]},
    {.bus = &buses[1], .antenna = &paths[2]},
};
typedef char one_port_per_slot[(sizeof ports / sizeof *ports ==
                                sizeof instances / sizeof *instances) ? 1 : -1];
