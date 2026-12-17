// SPDX-License-Identifier: GPL-2.0-only
/* Exercise a full RX through the production scanner with a frame transport
 * and flat memory platform. No Arduino headers, CH552 SDK or CDC code. */
#include "platform.h"
#define RADIOCTL_DESCRIPTOR
#include "sim_sx1262.h"
#define platform_read(pin) (pin)
#define RADIO_ENABLED enabled
#include "engine.h"

static void command(uint8_t token, uint8_t op, uint8_t n)
{
    request[0] = CTL_REQUEST;
    request[1] = token;
    request[2] = op;
    request[3] = op == CTL_HELLO ? 255 : 0;
    in_length = n + 4;
    fw_command();
    assert(output[0] == CTL_REPLY && output[1] == token && output[4] == CTL_REPLY_OK);
    fw_sent();
}

int main(void)
{
    static const uint8_t phy[] = {
        1, 0, 24, 221, 25, 72, 232, 1, 0, 7, 0, 0, 0, 5, 0, 0, 0,
        18, 0, 0, 0, 8, 0, 0, 0
    };
    fw_init();
    run(1000);
    request[4] = 1;
    command(1, CTL_HELLO, 1);
    memcpy(request + 4, phy, sizeof phy);
    command(2, CTL_CONFIGURE, sizeof phy);
    command(3, CTL_RX, 0);
    run(1000);
    assert(radio_state() == CTL_STATE_RX);
    full_payload = true;
    raise_irq(RX_DONE);
    run(1000);
    fw_event();
    assert(output[2] == CTL_EVENT_OBSERVATION);
    fw_sent();
    fw_event();
    assert(packet_output && backend_packet_size == 255 && output[1] == 3);
    for (unsigned i = 0; i < 255; ++i)
        assert(backend_packet_byte(i) == i);
    fw_sent();
    fw_disconnect();
    run(1000);
    assert(radio_state() == CTL_STATE_IDLE);
    return 0;
}
