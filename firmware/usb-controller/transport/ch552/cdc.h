// SPDX-License-Identifier: GPL-2.0-only
#pragma once
extern volatile __bit UpPoint2BusyFlag;
#define io_lost() (!USBSerial() || radioctl_usb_session_lost())
#define io_busy() UpPoint2BusyFlag
#define io_available USBSerial_available
#define io_read USBSerial_read
#define io_write USBSerial_write
#define io_flush USBSerial_flush
