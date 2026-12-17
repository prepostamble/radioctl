// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "board.h"

#define FW_ROM __code
#ifdef CONTROLLER_UK_TX
/* Independent of the RX buffer even during a partial CDC request. */
#define FW_INPUT __xdata
/* Leave room for the linker's four-byte direct-RAM overlay. */
#define FW_LOCAL __idata
#else
#define FW_INPUT __idata
#define FW_LOCAL __data
#endif
#define FW_OUTPUT __xdata
#define FW_FAST __data
#define FW_PARAM __pdata
#define FW_BIT __bit
#define platform_init board_init
#define platform_ms millis
#define platform_us micros
#define platform_delay_us delayMicroseconds
#define platform_delay_ms delay
#define platform_read(pin) (pin)
#define platform_write(pin, value) ((pin) = (value))
#define platform_enter(saved) do { (saved) = EA; EA = 0; } while (0)
#define platform_leave(saved) do { EA = (saved); } while (0)
#ifdef BOARD_WIDE_SPI
typedef uint16_t platform_spi_size_t;
#else
typedef uint8_t platform_spi_size_t;
#endif
void platform_spi(const uint8_t * FW_PARAM command, FW_PARAM platform_spi_size_t sent,
                  uint8_t * FW_PARAM reply, FW_PARAM uint8_t received);
bool platform_irq_take(void);
#define FW_STORAGE __xdata
#ifdef __SDCC
#define FW_FAST_MATH "fast_math.h"
#endif
#define FW_HELPER
#ifdef __SDCC
/* Fixed response sizes are checked when generating the descriptor. */
#define FW_CHECK(condition) ((void)0)
#else
#include <assert.h>
#define FW_CHECK assert
#endif
