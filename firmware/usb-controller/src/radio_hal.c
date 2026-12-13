// SPDX-License-Identifier: GPL-2.0-only
#include "board.h"

void board_init_radio_pins(void)
{
    const uint8_t p1_outputs = (1 << 5) | (1 << 7);
    const uint8_t p1_inputs = (1 << 1) | (1 << 4);
    const uint8_t p1_miso = 1 << 6;
    const uint8_t p3_outputs = (1 << 0) | (1 << 1) | (1 << 3) | (1 << 4);
    const uint8_t p3_dio1 = 1 << 2;

    /* These pins use GPIO even if an alternate function was enabled earlier. */
    SPI0_CTRL &= ~(bS0_MISO_OE | bS0_MOSI_OE | bS0_SCK_OE);
    SCON = 0;
    SCON1 = 0;
    PWM_CTRL &= ~(bPWM1_OUT_EN | bPWM2_OUT_EN);

    RADIO_TXEN = 0;
    RADIO_RXEN = 0;
    RADIO_NRESET = 0;
    RADIO_SCK = 0;
    RADIO_MOSI = 0;
    RADIO_NSS = 1;

    /* MISO is high impedance while NSS is high. Bias it high for a defined idle. */
    RADIO_MISO = 1;

    /* Preserve unrelated pins, including the two USB pins on port 3. */
    P1_MOD_OC = (P1_MOD_OC & ~(p1_outputs | p1_inputs)) | p1_miso;
    P1_DIR_PU = (P1_DIR_PU & ~p1_inputs) | p1_outputs | p1_miso;
    P3_MOD_OC &= ~(p3_outputs | p3_dio1);
    P3_DIR_PU = (P3_DIR_PU & ~p3_dio1) | p3_outputs;
}

static bool wait_radio_ready(void)
{
    if (RADIO_BUSY) {
        const uint32_t start = millis();
        do {
#ifdef CONTROLLER_TX
            if (RADIO_TXEN && !RADIO_ENABLED)
                return false;
#endif
            if ((uint32_t)(millis() - start) >= 100)
                return false;
        } while (RADIO_BUSY);
    }
#ifdef CONTROLLER_TX
    return !RADIO_TXEN || RADIO_ENABLED;
#else
    return true;
#endif
}

static uint8_t spi_transfer(uint8_t value)
{
    uint8_t received = 0;
    uint8_t mask;

    for (mask = 0x80; mask != 0; mask >>= 1) {
        RADIO_MOSI = (value & mask) != 0;
        delayMicroseconds(1);
        RADIO_SCK = 1;
        delayMicroseconds(1);
        if (RADIO_MISO)
            received |= mask;
        RADIO_SCK = 0;
    }
    return received;
}

void board_radio_exchange(const uint8_t * BOARD_SPI_PARAM command,
                          BOARD_SPI_PARAM uint8_t command_length,
                          uint8_t * BOARD_SPI_PARAM reply, BOARD_SPI_PARAM uint8_t reply_length)
{
    RADIO_NSS = 0;
    delayMicroseconds(1);
    while (command_length-- != 0)
        spi_transfer(*command++);
    while (reply_length-- != 0)
        *reply++ = spi_transfer(0);
    RADIO_NSS = 1;
    delayMicroseconds(2);
}

bool board_radio_transfer(const uint8_t *command, uint8_t command_length,
                          uint8_t *reply, uint8_t reply_length)
{
    if (!wait_radio_ready())
        return false;
    board_radio_exchange(command, command_length, reply, reply_length);
    return wait_radio_ready();
}

#ifndef CONTROLLER_TX
bool board_radio_trace(uint8_t *frame, uint8_t length)
{
    uint8_t i;

    if (!wait_radio_ready())
        return false;

    RADIO_NSS = 0;
    delayMicroseconds(1);
    for (i = 0; i < length; ++i)
        frame[i] = spi_transfer(frame[i]);
    RADIO_NSS = 1;
    delayMicroseconds(2);
    return wait_radio_ready();
}

uint8_t board_radio_output_faults(void)
{
    uint8_t faults = 0;

    /* Check live pin levels while the radio is deselected. */
    if (!RADIO_NSS)
        faults |= 1;
    RADIO_MOSI = 1;
    RADIO_SCK = 1;
    delayMicroseconds(2);
    if (!RADIO_MOSI)
        faults |= 2;
    if (!RADIO_SCK)
        faults |= 4;
    RADIO_SCK = 0;
    RADIO_MOSI = 0;
    delayMicroseconds(2);
    if (RADIO_MOSI)
        faults |= 8;
    if (RADIO_SCK)
        faults |= 16;
    return faults;
}
#endif

#ifndef CONTROLLER_SCAN
bool board_reset_radio(bool *busy_seen)
{
    uint8_t sample;

    *busy_seen = false;
    RADIO_NRESET = 0;
    delay(1);
    RADIO_NRESET = 1;
    for (sample = 0; sample < 10; ++sample) {
        if (RADIO_BUSY)
            *busy_seen = true;
        delay(1);
    }
    return wait_radio_ready();
}
#endif
