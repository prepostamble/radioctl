// SPDX-License-Identifier: GPL-2.0-only
/* stdio test fixture. Lines starting with ':' are local stimuli only. */
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include "platform.h"
#include <stdint.h>
static uint32_t now_ms;
#include "engine.h"

static char line[2 * sizeof(request) + 32];
static unsigned pos;
static bool offline, stalled;
#define io_lost() offline
#define io_busy() stalled
#define io_available() (line[pos] != 0)
#define io_read() line[pos++]
#define io_try_write(c) (putchar(c) != EOF)
#define io_flush() fflush(stdout)
#include "hex_stream.h"

int main(void)
{
    fw_init();
    while (fgets(line, sizeof(line), stdin)) {
        pos = 0;
        if (line[0] == ':') {
            if (!strcmp(line, ":disable\n")) enabled = false;
            else if (!strcmp(line, ":enable\n")) enabled = true;
            else if (!strcmp(line, ":disconnect\n")) offline = true;
            else if (!strcmp(line, ":stall\n")) stalled = true;
            else if (!strcmp(line, ":drain\n")) stalled = false;
            else if (!strncmp(line, ":advance:", 9)) now_ms += strtoul(line + 9, NULL, 10);
#if CTL_HAS_TX
            else if (!strcmp(line, ":fail\n")) fail = true;
            else if (!strcmp(line, ":block\n")) blocked = true;
            else if (!strcmp(line, ":counts\n")) {
                printf(":%u %lu\n", attempts, (unsigned long)sum);
                fflush(stdout);
                continue;
            }
#else
            else if (!strcmp(line, ":packet\n")) inject();
#endif
            else return 2;
            line[0] = 0;
        }
        do {
            stream_poll();
        } while (!stalled && !offline && (io_available() || out_length));
        for (unsigned i = 0; i < 4 && !stalled && !offline; ++i) {
            do {
                stream_poll();
            } while (out_length);
        }
        offline = false;
        puts(":ok");
        fflush(stdout);
    }
    return 0;
}
