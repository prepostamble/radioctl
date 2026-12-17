// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#define FW_LOCAL
#define FW_STORAGE
#define FW_ROM
#define FW_FAST
#define FW_BIT bool
#define FW_PARAM
#define FW_INPUT
#define FW_OUTPUT
#define FW_HELPER inline
#define FW_CHECK assert
#define platform_init() ((void)0)
