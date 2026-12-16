// SPDX-License-Identifier: GPL-2.0-only
#ifndef CONTROLLER_BOARD_H
#define CONTROLLER_BOARD_H

#include <Arduino.h>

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

void board_init_radio_pins(void);
#ifdef CONTROLLER_RADIOCTL
bool radioctl_usb_session_lost(void);
#endif
bool board_reset_radio(bool *busy_seen);
#ifdef CONTROLLER_SCAN
#define BOARD_SPI_PARAM __pdata
#else
#define BOARD_SPI_PARAM
#endif
/* WriteBuffer includes opcode and offset before up to 255 payload bytes. */
#ifdef CONTROLLER_UK_TX
typedef uint16_t board_command_size_t;
#else
typedef uint8_t board_command_size_t;
#endif
/* Caller gates on BUSY both before and after this raw SPI exchange. */
void board_radio_exchange(const uint8_t * BOARD_SPI_PARAM command,
                          BOARD_SPI_PARAM board_command_size_t command_length,
                          uint8_t * BOARD_SPI_PARAM reply, BOARD_SPI_PARAM uint8_t reply_length);
bool board_radio_transfer(const uint8_t *command, board_command_size_t command_length,
                          uint8_t *reply, uint8_t reply_length);
#ifndef CONTROLLER_TX
bool board_radio_trace(uint8_t *frame, uint8_t length);
uint8_t board_radio_output_faults(void);
#endif

#endif
