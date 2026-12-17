// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <stdbool.h>
#include "record.h"

/* Slot is an independent erase unit. Program a complete aligned record
 * once. The authoritative commit point is a separate durable monotone
 * generation anchor, never a search for the newest readable page. */
#define JOURNAL_BYTES 64
struct journal {
    void *device;
    uint16_t slots;
    uint64_t binding;  /* controller + domain + policy revision */
    uint64_t epoch;    /* trusted continuous clock identity */
    bool (*read)(void *, uint16_t, uint8_t *);
    bool (*erase)(void *, uint16_t);
    bool (*program)(void *, uint16_t, const uint8_t *);
    bool (*sync)(void *);
    bool (*anchor)(void *, uint64_t *);
    bool (*advance)(void *, uint64_t expected); /* durable compare-and-increment */
    uint64_t generation;
    bool ready;
};

bool journal_open(struct journal *, struct checkpoint *);
bool journal_store(struct journal *, const struct checkpoint *);
/* Factory-only. Requires a trusted never-used zero anchor. */
bool journal_commission(struct journal *, uint64_t now);
