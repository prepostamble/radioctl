// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "platform.h"
#include "radioctl_abi.h"
#if CTL_HAS_TX
/* WriteBuffer must keep opcode, offset and payload under one CS. */
typedef char spi_count_must_fit[((platform_spi_size_t)(CTL_MAX_TX + 2) == CTL_MAX_TX + 2) ? 1 : -1];
bool sx_transfer(const uint8_t *command, platform_spi_size_t command_length,
                 uint8_t *reply, uint8_t reply_length);
#endif

/* Boards may supply independent bus bindings, e.g. for external capture. */
#ifndef SX_EXTERNAL_IO
#define scan_io_now platform_us
#define scan_io_enabled() platform_read(RADIO_ENABLED)
#define scan_io_busy() platform_read(RADIO_BUSY)
#define scan_io_reset(value) platform_write(RADIO_NRESET, value)
#define scan_io_rxen(value) platform_write(RADIO_RXEN, value)
#define scan_io_spi platform_spi
#define scan_io_irq platform_irq_take
#else
uint32_t scan_io_now(void);
bool scan_io_enabled(void);
bool scan_io_busy(void);
void scan_io_reset(bool released);
void scan_io_rxen(bool enabled);
void scan_io_spi(const uint8_t *frame, uint8_t sent, uint8_t *reply, uint8_t received);
bool scan_io_irq(void);
#endif
