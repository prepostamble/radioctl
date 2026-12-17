// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "peripherals.h"
#define BOARD_UART uart0
#define BOARD_UART_TX 0
#define BOARD_UART_RX 1
#define BOARD_SESSION 2
#define BOARD_PERMIT 3
#define BOARD_RF_ENABLE 6
extern const struct rp_device sockets[2];
