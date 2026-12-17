// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <stdint.h>

struct checkpoint {
    uint64_t written_ms;
    uint64_t expires_ms;
    uint32_t debt;
};
