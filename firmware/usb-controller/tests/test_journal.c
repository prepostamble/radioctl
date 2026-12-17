// SPDX-License-Identifier: GPL-2.0-only
/* Fault injection at every byte of a rotation, including the first wrap. */
#include <assert.h>
#include <string.h>
#include "journal.h"

struct chip {
    uint8_t pages[4][JOURNAL_BYTES];
    uint64_t counter;
    unsigned wear[4];
    int cut;
};
static bool step(struct chip *d) { return d->cut-- > 0; }

static bool read_page(void *device, uint16_t i, uint8_t *out)
{
    struct chip *d = device;
    if (!step(d))
        return false;
    memcpy(out, d->pages[i], JOURNAL_BYTES);
    return true;
}

static bool erase(void *device, uint16_t i)
{
    struct chip *d = device;
    ++d->wear[i];
    for (unsigned k = 0; k < JOURNAL_BYTES; ++k) {
        if (!step(d))
            return false;
        d->pages[i][k] = 255;
    }
    return true;
}

static bool program(void *device, uint16_t i, const uint8_t *data)
{
    struct chip *d = device;
    for (unsigned k = 0; k < JOURNAL_BYTES; ++k) {
        if (!step(d))
            return false;
        assert(d->pages[i][k] == 255);
        d->pages[i][k] &= data[k];
    }
    return true;
}

static bool flush(void *device) { return step(device); }
static bool anchor(void *device, uint64_t *counter)
{
    struct chip *d = device;
    *counter = d->counter;
    return step(d);
}

static bool advance(void *device, uint64_t expected)
{
    struct chip *d = device;
    if (expected != d->counter || !step(d))
        return false;
    ++d->counter;
    return step(d); /* power lost after durable advance */
}

int main(void)
{
    struct chip d = {.cut = 10000};
    struct journal j = {&d, 4, 33, 7, read_page, erase, program, flush, anchor, advance, 0, false};
    struct checkpoint out;
    assert(!journal_open(&j, &out));
    assert(journal_commission(&j, 100));
    assert(!journal_commission(&j, 100));
    assert(journal_open(&j, &out));
    for (unsigned debt = 1; debt <= 3; ++debt)
        assert(journal_store(&j, &(struct checkpoint){101, 200, debt}));
    struct chip original = d;
    unsigned old = 0, charged = 0, success = 0;
    for (int cut = 0; cut < 140; ++cut) {
        d = original;
        assert(journal_open(&j, &out));
        d.cut = cut;
        bool accepted = journal_store(&j, &(struct checkpoint){102, 201, 4});
        d.cut = 10000;
        assert(journal_open(&j, &out));
        assert(out.debt == (d.counter == 5 ? 4U : 3U));
        if (accepted) {
            assert(out.debt == 4);
            ++success;
        } else if (out.debt == 4)
            ++charged;
        else
            ++old;
    }
    assert(old && charged && success);
    for (unsigned bit = 0; bit < JOURNAL_BYTES * 8; ++bit) {
        d = original;
        d.pages[0][bit / 8] ^= 1u << (bit % 8);
        assert(!journal_open(&j, &out));
        assert(!journal_store(&j, &out));
    }
    d = original;
    ++j.binding;
    assert(!journal_open(&j, &out));
    --j.binding;
    ++j.epoch;
    assert(!journal_open(&j, &out));
    --j.epoch;
    assert(journal_open(&j, &out));
    for (unsigned i = 0; i < 32; ++i)
        assert(journal_store(&j, &out));
    for (unsigned i = 0; i < 4; ++i)
        assert(d.wear[i] == 9);
    ++d.counter;
    assert(!journal_store(&j, &out));
    assert(!journal_open(&j, &out));
    return 0;
}
