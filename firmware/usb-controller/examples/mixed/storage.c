// SPDX-License-Identifier: GPL-2.0-only
/* POSIX durability fixture. The separate anchor file models a trusted
 * monotone device. It is NOT tamper resistant or a clock source. */
#define _POSIX_C_SOURCE 200809L
#include "journal.h"
#include <fcntl.h>
#include <unistd.h>
#include <string.h>
#include <sys/file.h>

struct files { int pages, counter; };
static struct files disk;

static bool page_read(void *d, uint16_t slot, uint8_t *bytes)
{
    return pread(((struct files *)d)->pages, bytes, JOURNAL_BYTES,
                 slot * JOURNAL_BYTES) == JOURNAL_BYTES;
}

static bool program(void *d, uint16_t slot, const uint8_t *bytes)
{
    return pwrite(((struct files *)d)->pages, bytes, JOURNAL_BYTES,
                  slot * JOURNAL_BYTES) == JOURNAL_BYTES;
}

static bool erase(void *d, uint16_t slot)
{
    uint8_t bytes[JOURNAL_BYTES];
    memset(bytes, 0xff, sizeof bytes);
    return program(d, slot, bytes);
}

static bool flush(void *d) { return !fsync(((struct files *)d)->pages); }

static bool anchor(void *d, uint64_t *seq)
{
    uint64_t pair[2];
    if (pread(((struct files *)d)->counter, pair, sizeof pair, 0) != sizeof pair ||
        pair[0] != ~pair[1])
        return false;
    *seq = pair[0];
    return true;
}

static bool save(int fd, uint64_t seq)
{
    uint64_t pair[] = {seq, ~seq};
    return pwrite(fd, pair, sizeof pair, 0) == sizeof pair && !fsync(fd);
}

static bool advance(void *d, uint64_t seq)
{
    uint64_t actual;
    return anchor(d, &actual) && actual == seq && save(((struct files *)d)->counter, seq + 1);
}

struct journal domain = {&disk, 4, 0x5241440100ULL, 1, page_read, erase, program, flush,
                         anchor, advance, 0, false};

bool storage_open(const char *dir, bool factory, uint64_t now)
{
    int flags = O_RDWR | O_NOFOLLOW | (factory ? O_CREAT | O_EXCL : 0);
    if (chdir(dir))
        return false;
    disk.counter = open("anchor", flags, 0600);
    if (disk.counter < 0 || flock(disk.counter, LOCK_EX | LOCK_NB))
        return false;
    disk.pages = open("pages", flags, 0600);
    if (disk.pages < 0)
        return false;
    return !factory || (save(disk.counter, 0) && journal_commission(&domain, now));
}
