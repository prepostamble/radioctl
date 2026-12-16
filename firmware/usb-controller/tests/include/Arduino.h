// SPDX-License-Identifier: GPL-2.0-only
#ifndef TEST_ARDUINO_H
#define TEST_ARDUINO_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define __bit bool

extern bool P1_1, P1_5, P3_2, P3_3, P3_4;

#ifdef TEST_TX_PINS
extern bool P1_4, P1_6, P1_7, P3_0, P3_1;
extern uint8_t SPI0_CTRL, SCON, SCON1, PWM_CTRL, P1_MOD_OC, P1_DIR_PU, P3_MOD_OC, P3_DIR_PU;
#define bS0_MISO_OE 1
#define bS0_MOSI_OE 2
#define bS0_SCK_OE 4
#define bPWM1_OUT_EN 1
#define bPWM2_OUT_EN 2
void delayMicroseconds(unsigned us);
#endif

uint32_t millis(void);
void delay(uint32_t ms);
bool USBSerial(void);
uint8_t USBSerial_available(void);
char USBSerial_read(void);
uint8_t USBSerial_write(char value);
void USBSerial_flush(void);

#endif
