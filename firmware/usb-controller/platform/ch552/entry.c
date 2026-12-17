// SPDX-License-Identifier: GPL-2.0-only
#include "board.h"

/* CH55xduino's timer helper reserves the first five bytes of register bank 1. */
__idata __at (0x08) volatile uint32_t timer0_overflow_count = 0;
__idata __at (0x0c) volatile uint8_t timer0_overflow_count_5th_byte = 0;
void Timer0Interrupt(void) __interrupt(INT_NO_TMR0) __using(1);

void USBInterrupt(void);
void setup(void);
void loop(void);


void platform_usb_interrupt(void) __interrupt(INT_NO_USB)
{
    USBInterrupt();
}

#ifdef BOARD_CAPTURE_INPUT
static volatile __bit edge_pending;
static __bit previous_high;
/* Sample the board-selected pin every 64 us at 16 MHz. */
void platform_capture(void) __interrupt(INT_NO_TMR2)
{
    TF2 = 0;
    if (BOARD_CAPTURE_INPUT && !previous_high)
        edge_pending = 1;
    previous_high = BOARD_CAPTURE_INPUT;
}

#endif

/* Only install the selected interrupt vectors. */
void main(void)
{
    init();
    setup();
#ifdef BOARD_CAPTURE_INPUT
    T2CON = 0;
    T2MOD = bT2_CLK;
    RCAP2H = TH2 = 0xff;
    RCAP2L = TL2 = 0;
    ET2 = TR2 = 1;
#endif
    for (;;)
        loop();
}

#ifdef BOARD_CAPTURE_INPUT
bool platform_irq_take(void)
{
    if (edge_pending) {
        edge_pending = 0;
        return true;
    }
    return BOARD_CAPTURE_INPUT;
}
#endif
