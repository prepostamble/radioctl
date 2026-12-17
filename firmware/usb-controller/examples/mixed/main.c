// SPDX-License-Identifier: GPL-2.0-only
/* Host-only fixture. Test controls below never enter the wire ABI. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "platform.h"
#include "model.h"
#include "registry.h"
#include "controller.h"

extern bool storage_open(const char *, bool, uint64_t);
static uint64_t now = 1000;
static bool invalid;
uint32_t platform_ms(void) { return (uint32_t)now; }
bool clock_read(uint64_t *p) { *p = now; return !invalid; }

static unsigned pos, quota = 51, credit, used;
static char input[1024], wire[512];
static bool offline;
#define io_lost() offline
#define io_busy() false
#define io_available() (input[pos] != 0)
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

static void poll_once(void)
{
    credit = quota;
    stream_poll();
}

int main(int argc, char **argv)
{
    if (argc != 4)
        return 1;
    now = strtoull(argv[3], NULL, 10);
    bool factory = !strcmp(argv[2], "factory");
    bool opened = storage_open(argv[1], factory, now);
    if (factory && !opened)
        return 1;
    if (opened)
        budget_init();
    for (unsigned i = 0; i < INSTANCE_COUNT; ++i)
        ports[i].enabled = true;
    if (!controller_init())
        return 1;
    while (fgets(input, sizeof input, stdin)) {
        unsigned i, n, seed;
        pos = input[0] == '@' ? 0 : strlen(input);
        if (!pos) {
            /* Regular frame. */
        } else if (!strcmp(input, ":disconnect\n")) {
            offline = true;
            poll_once();
            offline = false;
            used = 0;
        } else if (!strcmp(input, ":counts\n")) {
            printf(":%u %u\n", charged_ms(), pending_count());
            fflush(stdout);
            continue;
        } else if (sscanf(input, ":advance:%u", &n) == 1)
            now += n;
        else if (sscanf(input, ":clock:%u", &n) == 1)
            now = n;
        else if (!strcmp(input, ":invalid\n"))
            invalid = true;
        else if (sscanf(input, ":quota:%u", &n) == 1)
            quota = n;
        else if (sscanf(input, ":bus:%u:%u", &i, &n) == 2 && i < INSTANCE_COUNT) {
            if (n)
                (void)claim(ports[i].bus, 32);
            else
                (void)release(ports[i].bus, 32);
        } else if (sscanf(input, ":fault:%u:%u", &i, &n) == 2 && i < INSTANCE_COUNT)
            ports[i].failure = n;
        else if (sscanf(input, ":enable:%u:%u", &i, &n) == 2 && i < INSTANCE_COUNT)
            ports[i].enabled = n;
        else if (sscanf(input, ":irq:%u:%u", &i, &n) == 2 && i < INSTANCE_COUNT) {
            if (n == ports[i].epoch && ports[i].sending)
                ports[i].irq = n;
        } else if (sscanf(input, ":packet:%u:%u:%u", &i, &n, &seed) == 3 &&
                   i < INSTANCE_COUNT && n <= sizeof ports[i].data) {
            if (ports[i].active && !ports[i].sending) {
                for (unsigned j = 0; j < n; ++j)
                    ports[i].data[j] = seed + j;
                ports[i].length = n;
                ports[i].irq = ports[i].epoch;
            }
        } else if (!strcmp(input, ":crash\n"))
            _Exit(0);
        else
            return 2;
        for (unsigned k = quota < 51 && pos ? 1 : 160; k; --k)
            poll_once();
        puts(":ok");
        fflush(stdout);
    }
    fw_shutdown();
    assert(!pending_count());
    for (unsigned i = 0; i < INSTANCE_COUNT; ++i)
        assert(!ports[i].antenna->owner);
    return 0;
}
