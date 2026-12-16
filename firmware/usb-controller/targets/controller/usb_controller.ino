// SPDX-License-Identifier: GPL-2.0-only
#include "platform.h"
#include "cdc.h"
#include "engine.h"
#include "hex_stream.h"

void setup(void)
{
    fw_init();
}

void loop(void)
{
    stream_poll();
}
