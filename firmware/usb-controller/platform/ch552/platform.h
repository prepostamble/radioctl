// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "board.h"

#define FW_ROM __code
#define FW_INPUT __idata
#define FW_OUTPUT __xdata
#define FW_FAST __data
#define FW_PARAM __pdata
#define FW_BIT __bit
#define platform_init board_init_radio_pins
#define platform_ms millis
#define FW_HELPER
#ifdef __SDCC
/* Fixed response sizes are checked when generating the descriptor. */
#define FW_CHECK(condition) ((void)0)
#else
#include <assert.h>
#define FW_CHECK assert
#endif
