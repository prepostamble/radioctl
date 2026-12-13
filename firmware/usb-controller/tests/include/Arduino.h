// SPDX-License-Identifier: GPL-2.0-only
#ifndef TEST_ARDUINO_H
#define TEST_ARDUINO_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define __bit bool

extern bool P1_1, P1_5, P3_2, P3_3, P3_4;

uint32_t millis(void);
void delay(uint32_t ms);
bool USBSerial(void);
uint8_t USBSerial_available(void);
char USBSerial_read(void);
uint8_t USBSerial_write(char value);
void USBSerial_flush(void);

#endif
