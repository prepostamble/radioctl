// SPDX-License-Identifier: GPL-2.0-only
#include "board.h"
#include "USBhandler.h"

/* The core handles enumeration. Supply its CDC callbacks and one bounded IN
 * slice per loop, with the same endpoint and 1200-baud bootloader convention. */
static __xdata uint8_t coding[7] = {0, 0xe1, 0, 0, 0, 0, 8};
static volatile __data uint8_t rx_count;
static volatile __data uint8_t rx_offset;
static volatile __bit line_open;
static volatile __data uint8_t tx_count;
volatile __bit UpPoint2BusyFlag;
#ifdef CONTROLLER_RADIOCTL
static volatile __bit session_lost;
static __bit dtr;

bool radioctl_usb_session_lost(void)
{
    bool lost;

    if (!session_lost)
        return false;
    __critical {
        lost = session_lost;
        session_lost = false;
        tx_count = 0;
    }
    return lost;
}
#endif

void resetCDCParameters(void)
{
    rx_count = tx_count = 0;
#ifdef CONTROLLER_RADIOCTL
    session_lost = true;
    dtr = false;
#endif
    line_open = UpPoint2BusyFlag = 0;
}

void setLineCodingHandler(void)
{
    uint8_t i;

    for (i = 0; i < sizeof(coding) && i < USB_RX_LEN; ++i)
        coding[i] = Ep0Buffer[i];
}

uint16_t getLineCodingHandler(void)
{
    uint8_t i;

    for (i = 0; i < sizeof(coding); ++i)
        Ep0Buffer[i] = coding[i];
    return sizeof(coding);
}

void setControlLineStateHandler(void)
{
    uint8_t state = Ep0Buffer[2];

#ifdef CONTROLLER_RADIOCTL
    if ((line_open && !state) || (dtr && !(state & 1))) {
        session_lost = true;
        /* Discard bytes received by the old CDC session. Let the next
         * session provide a new frame without inheriting a held OUT packet. */
        rx_count = 0;
        UEP2_CTRL = (UEP2_CTRL & ~MASK_UEP_R_RES) | UEP_R_RES_ACK;
    }
    dtr = state & 1;
#endif
    line_open = state != 0;
    if (!(state & 1) && coding[0] == 0xb0 && coding[1] == 4 && !coding[2] && !coding[3]) {
        RADIO_TXEN = RADIO_RXEN = RADIO_NRESET = 0;
        USB_CTRL = 0;
        EA = 0;
        TMOD = 0;
        delayMicroseconds(50000);
        delayMicroseconds(50000);
        __asm__("lcall #0x3800");
        for (;;)
            ;
    }
}

bool USBSerial(void)
{
    return line_open;
}

uint8_t USBSerial_available(void)
{
    return rx_count;
}

char USBSerial_read(void)
{
    char value = 0;
#ifdef CONTROLLER_RADIOCTL
    /* CDC reset or close can clear rx_count in the USB interrupt. Keep
     * endpoint ownership and the count update in one short critical section. */
    __critical {
        if (!session_lost && rx_count) {
#else
        if (rx_count) {
#endif
            value = Ep2Buffer[rx_offset++];
            if (!--rx_count)
                UEP2_CTRL = (UEP2_CTRL & ~MASK_UEP_R_RES) | UEP_R_RES_ACK;
        }
#ifdef CONTROLLER_RADIOCTL
    }
#endif
    return value;
}

uint8_t USBSerial_write(__data char value)
{
    /* A short CDC packet completes the USB transfer without a separate ZLP. */
    if (!line_open || UpPoint2BusyFlag || tx_count >= MAX_PACKET_SIZE - 1)
        return 0;
    Ep2Buffer[MAX_PACKET_SIZE + tx_count++] = value;
    return 1;
}

void USBSerial_flush(void)
{
    __data uint8_t interrupt_enable = USB_INT_EN;

#ifdef CONTROLLER_RADIOCTL
    USB_INT_EN &= ~(bUIE_TRANSFER | bUIE_BUS_RST);
    if (!session_lost && !UpPoint2BusyFlag && tx_count) {
#else
    USB_INT_EN &= ~bUIE_TRANSFER;
    if (!UpPoint2BusyFlag && tx_count) {
#endif
        UEP2_T_LEN = tx_count;
        tx_count = 0;
        UpPoint2BusyFlag = 1;
        UEP2_CTRL = (UEP2_CTRL & ~MASK_UEP_T_RES) | UEP_T_RES_ACK;
    }
    USB_INT_EN = interrupt_enable;
}

void USB_EP2_IN(void)
{
    UEP2_T_LEN = 0;
    UEP2_CTRL = (UEP2_CTRL & ~MASK_UEP_T_RES) | UEP_T_RES_NAK;
    UpPoint2BusyFlag = 0;
}

void USB_EP2_OUT(void)
{
    if (U_TOG_OK && USB_RX_LEN) {
        rx_offset = 0;
        rx_count = USB_RX_LEN;
        UEP2_CTRL = (UEP2_CTRL & ~MASK_UEP_R_RES) | UEP_R_RES_NAK;
    }
}
