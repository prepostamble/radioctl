// SPDX-License-Identifier: GPL-2.0-only
/* A frame-oriented test port. No serial transport or Arduino runtime. */
#include "platform.h"
#include "engine.h"

static void submit(uint8_t token, uint8_t op, uint8_t size)
{
    request[0] = CTL_REQUEST;
    request[1] = token;
    request[2] = op;
    request[3] = op == CTL_HELLO ? 255 : 0;
    in_length = 4 + size;
    fw_command();
    assert(output[0] == CTL_REPLY && output[1] == token && output[4] == CTL_REPLY_OK);
    fw_sent();
}

int main(void)
{
    fw_init();
    request[4] = 1;
    request[5] = 2;
    submit(1, CTL_HELLO, 2);
    submit(2, CTL_RX, 0);
    mailbox = 42;
    backend_packet_pending = true;
    fw_event();
    assert(output[1] == 2 && output[2] == CTL_EVENT_PACKET && out_length == 7);
    assert(output[4] == 1 && output[6] == 0 && backend_packet_byte(0) == 42);
    fw_sent();
    request[4] = 2;
    submit(3, CTL_CANCEL, 1);
    fw_event();
    assert(output[1] == 2 && output[2] == CTL_EVENT_COMPLETE && output[4] == CTL_CANCELLED);
    fw_sent();
    fw_disconnect();
    return 0;
}
