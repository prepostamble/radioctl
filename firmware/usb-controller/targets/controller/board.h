// SPDX-License-Identifier: GPL-2.0-only
#ifndef CONTROLLER_BOARD_H
#define CONTROLLER_BOARD_H

#include <Arduino.h>

#ifdef __SDCC
#define FW_FAST_MATH "fast_math.h"
#endif
#define board_quiesce() (RADIO_TXEN = RADIO_RXEN = RADIO_NRESET = 0)

// CH552G pins for the supported controller wiring.
#define RADIO_DIO1 P3_2
#define RADIO_BUSY P1_4
#define RADIO_NRESET P1_5
#define RADIO_MISO P1_6
#define RADIO_MOSI P1_7
#define RADIO_SCK P3_1
#define RADIO_NSS P3_0
#define RADIO_TXEN P3_3
#define RADIO_RXEN P3_4
#define RADIO_ENABLED P1_1

#define BOARD_P1_OUTPUTS ((1 << 5) | (1 << 7))
#define BOARD_P1_INPUTS ((1 << 1) | (1 << 4))
#define BOARD_P1_MISO (1 << 6)
#define BOARD_P3_OUTPUTS ((1 << 0) | (1 << 1) | (1 << 3) | (1 << 4))
#define BOARD_P3_DIO1 (1 << 2)

void board_init(void);
#ifdef CONTROLLER_RADIOCTL
bool radioctl_usb_session_lost(void);
#endif
/* Static registration of a rising-edge capture, with live level fallback. */
#define BOARD_CAPTURE_INPUT RADIO_DIO1
#define BOARD_SPI_CS RADIO_NSS
#define BOARD_SPI_CLOCK RADIO_SCK
#define BOARD_SPI_OUT RADIO_MOSI
#define BOARD_SPI_IN RADIO_MISO
#ifdef CONTROLLER_UK_TX
#define BOARD_LARGE_INPUT
#define BOARD_WIDE_SPI
#endif
#endif
