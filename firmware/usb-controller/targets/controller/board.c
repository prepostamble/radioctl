// SPDX-License-Identifier: GPL-2.0-only
#include "board.h"

void board_init(void)
{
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
    P1_MOD_OC = (P1_MOD_OC & ~(BOARD_P1_OUTPUTS | BOARD_P1_INPUTS)) | BOARD_P1_MISO;
    P1_DIR_PU = (P1_DIR_PU & ~BOARD_P1_INPUTS) | BOARD_P1_OUTPUTS | BOARD_P1_MISO;
    P3_MOD_OC &= ~(BOARD_P3_OUTPUTS | BOARD_P3_DIO1);
    P3_DIR_PU = (P3_DIR_PU & ~BOARD_P3_DIO1) | BOARD_P3_OUTPUTS;
}
