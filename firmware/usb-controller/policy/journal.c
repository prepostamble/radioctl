// SPDX-License-Identifier: GPL-2.0-only
#include "journal.h"
#include <string.h>

static void put(uint8_t *p, uint64_t n, unsigned width)
{
    while (width--) {
        *p++ = (uint8_t)n;
        n >>= 8;
    }
}

static uint64_t get(const uint8_t *p, unsigned width)
{
    uint64_t n = 0;
    while (width)
        n = (n << 8) | p[--width];
    return n;
}

static uint32_t checksum(const uint8_t *p)
{
    uint32_t crc = UINT32_MAX;
    for (unsigned i = 0; i < 60; ++i) {
        crc ^= p[i];
        for (unsigned bit = 0; bit < 8; ++bit)
            crc = (crc >> 1) ^ ((crc & 1) ? 0xedb88320U : 0);
    }
    return ~crc;
}

static bool bound(const struct journal *j)
{
    return j->slots >= 2 && j->binding && j->epoch;
}

bool journal_open(struct journal *j, struct checkpoint *out)
{
    uint8_t page[JOURNAL_BYTES];
    uint64_t seq;
    j->ready = false;
    if (!bound(j) || !j->anchor(j->device, &seq) || !seq ||
        !j->read(j->device, seq % j->slots, page) ||
        memcmp(page, "RCTL\1\0\0\0", 8) || get(page + 8, 8) != j->binding ||
        get(page + 16, 8) != j->epoch || get(page + 24, 8) != seq ||
        get(page + 52, 8) || get(page + 60, 4) != checksum(page))
        return false;
    *out = (struct checkpoint){get(page + 32, 8), get(page + 40, 8), get(page + 48, 4)};
    j->generation = seq;
    j->ready = true;
    return true;
}

bool journal_store(struct journal *j, const struct checkpoint *next)
{
    uint8_t page[JOURNAL_BYTES] = "RCTL\1", check[JOURNAL_BYTES];
    uint64_t seq;
    bool ready = j->ready;
    j->ready = false; /* Any uncertainty requires reopening from trusted storage. */
    if (!ready || !bound(j) || !j->anchor(j->device, &seq) ||
        seq != j->generation || seq == UINT64_MAX)
        return false;
    ++seq;
    uint16_t slot = seq % j->slots;
    put(page + 8, j->binding, 8);
    put(page + 16, j->epoch, 8);
    put(page + 24, seq, 8);
    put(page + 32, next->written_ms, 8);
    put(page + 40, next->expires_ms, 8);
    put(page + 48, next->debt, 4);
    put(page + 60, checksum(page), 4);
    if (!j->erase(j->device, slot) || !j->program(j->device, slot, page) ||
        !j->sync(j->device) || !j->read(j->device, slot, check) ||
        memcmp(page, check, sizeof page) || !j->advance(j->device, seq - 1) ||
        !j->anchor(j->device, &j->generation) || j->generation != seq)
        return false;
    j->ready = true;
    return true;
}

bool journal_commission(struct journal *j, uint64_t now)
{
    j->ready = bound(j) && j->anchor(j->device, &j->generation) && !j->generation;
    return journal_store(j, &(struct checkpoint){now, now, 0});
}
