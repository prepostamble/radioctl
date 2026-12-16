// SPDX-License-Identifier: GPL-2.0-only
#include "board.h"

/* CH55xduino's timer helper reserves the first five bytes of register bank 1. */
__idata __at (0x08) volatile uint32_t timer0_overflow_count = 0;
__idata __at (0x0c) volatile uint8_t timer0_overflow_count_5th_byte = 0;
void Timer0Interrupt(void) __interrupt(INT_NO_TMR0) __using(1);

void USBInterrupt(void);
void setup(void);
void loop(void);
volatile __bit scan_dio1_seen;
static __bit dio1_high;

void scanner_usb_interrupt(void) __interrupt(INT_NO_USB)
{
    USBInterrupt();
}

/* INT0 is falling-edge/active-low only. Sample the active-high SX1262 IRQ
 * from Timer 2, at 64 us on the 16 MHz controller. No SPI is performed in the ISR. */
void scanner_dio1_sample(void) __interrupt(INT_NO_TMR2)
{
    TF2 = 0;
    if (RADIO_DIO1 && !dio1_high)
        scan_dio1_seen = 1;
    dio1_high = RADIO_DIO1;
}

/* Keep the core's USB CDC and timer code without pulling in the unused UART,
 * touch and second external-interrupt handlers on the 14 KiB CH552. */
void main(void)
{
    init();
    setup();
    T2CON = 0;
    T2MOD = bT2_CLK;
    RCAP2H = TH2 = 0xff;
    RCAP2L = TL2 = 0;
    ET2 = TR2 = 1;
    for (;;)
        loop();
}

bool scan_io_irq(void)
{
    if (scan_dio1_seen) {
        scan_dio1_seen = 0;
        return true;
    }
    return RADIO_DIO1;
}
