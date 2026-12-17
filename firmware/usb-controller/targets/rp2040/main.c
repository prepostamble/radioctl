// SPDX-License-Identifier: GPL-2.0-only
/* Compile and link exercise, with the same virtual nodes as native.
 * No trusted ledger or clock on this board. Never allow TX. */
#include "platform.h"
#include "board.h"
#include "model.h"
#include "registry.h"
#include "controller.h"
#include "uart_stream.h"

bool budget_charge(uint32_t ms) { (void)ms; return false; }
bool budget_ok(void) { return false; }
void budget_settle(void) {}

int main(void)
{
    if (!controller_init())
        return 1;
    for (;;) {
        bool enabled = gpio_get(BOARD_PERMIT);
        for (unsigned i = 0; i < INSTANCE_COUNT; ++i)
            ports[i].enabled = enabled;
        stream_poll();
    }
}
