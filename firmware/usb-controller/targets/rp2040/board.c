// SPDX-License-Identifier: GPL-2.0-only
#include "platform.h"
#include "board.h"
#include "hardware/gpio.h"
#include "hardware/uart.h"

static struct rp_bus shared = {.spi = spi0, .baud = 1000000};
const struct rp_device sockets[] = {{&shared, 0, 17, 20}, {&shared, 1, 21, 22}};

void platform_init(void)
{
    /* Proposed breakout only. Never drive RF enable high in this target. */
    rp_output(BOARD_RF_ENABLE, false);
    gpio_init(BOARD_PERMIT);
    gpio_pull_down(BOARD_PERMIT);
    gpio_init(BOARD_SESSION);
    gpio_pull_down(BOARD_SESSION);
    for (unsigned i = 0; i < 2; ++i)
        rp_output(sockets[i].cs, true);
    rp_setup(&shared, 18, 19, 16);
    for (unsigned i = 0; i < 2; ++i)
        rp_route(&sockets[i], GPIO_IRQ_EDGE_RISE);
    uart_init(BOARD_UART, 115200);
    gpio_set_function(BOARD_UART_TX, GPIO_FUNC_UART);
    gpio_set_function(BOARD_UART_RX, GPIO_FUNC_UART);
}
