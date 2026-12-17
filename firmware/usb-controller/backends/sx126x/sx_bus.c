// SPDX-License-Identifier: GPL-2.0-only
#include "platform.h"
#include "sx_bus.h"

#ifdef CONTROLLER_TX
static bool wait_radio_ready(void)
{
    if (platform_read(RADIO_BUSY)) {
        const uint32_t start = platform_ms();
        do {
            if (platform_read(RADIO_TXEN) && !platform_read(RADIO_ENABLED))
                return false;
            if ((uint32_t)(platform_ms() - start) >= 100)
                return false;
        } while (platform_read(RADIO_BUSY));
    }
    return !platform_read(RADIO_TXEN) || platform_read(RADIO_ENABLED);
}

bool sx_transfer(const uint8_t *command, platform_spi_size_t command_length,
                          uint8_t *reply, uint8_t reply_length)
{
    if (!wait_radio_ready())
        return false;
    platform_spi(command, command_length, reply, reply_length);
    return wait_radio_ready();
}

#endif
