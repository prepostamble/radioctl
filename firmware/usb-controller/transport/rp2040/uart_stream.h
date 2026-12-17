// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "hardware/uart.h"
#include "hardware/gpio.h"
#define io_busy() false
#define io_available() uart_is_readable(BOARD_UART)
#define io_read() uart_getc(BOARD_UART)
#define io_flush() ((void)0)
static bool io_lost(void)
{
    if (gpio_get(BOARD_SESSION))
        return false;
    for (unsigned i = 0; i < 32 && io_available(); ++i)
        (void)io_read();
    return true;
}
static bool io_try_write(char c)
{
    if (!uart_is_writable(BOARD_UART))
        return false;
    uart_putc_raw(BOARD_UART, c);
    return true;
}
#include "hex_stream.h"
