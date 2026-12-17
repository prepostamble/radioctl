// SPDX-License-Identifier: GPL-2.0-only
/* Test controls never go through the command decoder. No physical I/O. */
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "platform.h"
#include "board.h"
#define FW_MANAGED_SHUTDOWN
#include "engine.h"

static unsigned available, pos, quota = 51, credit, used;
static char input[2 * sizeof(request) + 32], wire[2048];
static bool offline;
#define io_lost() offline
#define io_busy() false
#define io_available() (pos < available)
#define io_read() input[pos++]
#define io_flush() ((void)0)
static bool io_try_write(char c)
{
    if (!credit)
        return false;
    --credit;
    assert(used < sizeof wire);
    wire[used++] = c;
    if (c == '\n') {
        fwrite(wire, 1, used, stdout);
        used = 0;
    }
    return true;
}
#include "hex_stream.h"

static void service(unsigned steps)
{
    while (steps--) {
        credit = quota;
        stream_poll();
    }
}

int main(void)
{
    fw_init();
    for (unsigned i = 0; i < FW_RADIOS; ++i)
        test_enable(i, true);
    while (fgets(input, sizeof input, stdin)) {
        unsigned i, n, seed;
        pos = available = 0;
        if (input[0] == '@')
            available = strlen(input);
        else if (!strcmp(input, ":disconnect\n")) {
            offline = true;
            service(1);
            offline = false;
            used = 0;
        } else if (sscanf(input, ":quota:%u", &n) == 1)
            quota = n;
        else if (sscanf(input, ":advance:%u", &n) == 1) {
            test_advance(n);
            rtc += n;
        } else if (sscanf(input, ":clock:%u", &n) == 1)
            rtc = n;
        else if (!strcmp(input, ":invalid\n"))
            invalid_clock = true;
        else if (!strcmp(input, ":corrupt\n"))
            corrupt = true;
        else if (!strcmp(input, ":fail-store\n"))
            write_failed = true;
        else if (!strcmp(input, ":storage-ok\n"))
            write_failed = false;
        else if (!strcmp(input, ":reboot\n")) {
            /* Abrupt loss of RAM. No completion or shutdown callback. */
#if FW_RADIOS > 1
            memset(radios, 0, sizeof radios);
            next_radio = fw_index = 0;
#else
            configured = false;
            tx_token = active_token = next_config_id = 0;
#endif
            pos = available = used = 0;
            emit_phase = out_length = out_at = payload_at = 0;
            receiving = packet_output = false;
            negotiated_v2 = false;
            gate = (struct checkpoint_gate){0};
            fw_init();
        } else if (!strcmp(input, ":counts\n")) {
            printf(":%u %u %u %u %u\n", disk.debt, gate.pending, settlements, successes, used);
            fflush(stdout);
            continue;
        } else if (sscanf(input, ":payload:%u", &i) == 1 && i < FW_RADIOS) {
            putchar(':');
            for (unsigned k = 0; k < devices[i].size; ++k)
                printf("%02x", devices[i].payload[k]);
            puts("");
            fflush(stdout);
            continue;
        } else if (sscanf(input, ":done:%u", &i) == 1 && i < FW_RADIOS)
            test_complete(i);
        else if (sscanf(input, ":enable:%u:%u", &i, &n) == 2 && i < FW_RADIOS)
            test_enable(i, n);
        else if (sscanf(input, ":fault:%u:%u", &i, &n) == 2 && i < FW_RADIOS)
            test_fault(i, n);
        else if (sscanf(input, ":packet:%u:%u:%u", &i, &n, &seed) == 3 && i < FW_RADIOS)
            inject(i, n, seed);
        else if (!strcmp(input, ":drain\n"))
            quota = 51;
        else
            return 2;
        service(quota < 51 && !available ? 1 : 160);
        puts(":ok");
        fflush(stdout);
    }
    fw_shutdown();
    assert(!gate.pending);
    return 0;
}
