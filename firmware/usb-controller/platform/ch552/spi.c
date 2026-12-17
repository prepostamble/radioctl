// SPDX-License-Identifier: GPL-2.0-only
#include "platform.h"

static uint8_t spi_transfer(uint8_t value)
{
    uint8_t received = 0;
    uint8_t mask;

    for (mask = 0x80; mask != 0; mask >>= 1) {
        BOARD_SPI_OUT = (value & mask) != 0;
        platform_delay_us(1);
        BOARD_SPI_CLOCK = 1;
        platform_delay_us(1);
        if (BOARD_SPI_IN)
            received |= mask;
        BOARD_SPI_CLOCK = 0;
    }
    return received;
}

void platform_spi(const uint8_t * FW_PARAM command,
                          FW_PARAM platform_spi_size_t command_length,
                          uint8_t * FW_PARAM reply, FW_PARAM uint8_t reply_length)
{
    BOARD_SPI_CS = 0;
    platform_delay_us(1);
    while (command_length-- != 0)
        spi_transfer(*command++);
    while (reply_length-- != 0)
        *reply++ = spi_transfer(0);
    BOARD_SPI_CS = 1;
    platform_delay_us(2);
}
