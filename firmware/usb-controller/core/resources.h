// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <stdbool.h>
#include <stdint.h>

/* Main-loop only. One object per physical bus or RF path. The owner is
 * scope+1 so a zero-initialised resource is available. No recursive locks. */
struct resource { uint8_t owner; };

static inline bool claim(struct resource *r, uint8_t scope)
{
    if (r->owner)
        return false;
    r->owner = scope + 1;
    return true;
}

static inline bool release(struct resource *r, uint8_t scope)
{
    if (r->owner != scope + 1)
        return false;
    r->owner = 0;
    return true;
}
