// SPDX-License-Identifier: GPL-2.0-only
#include "model.h"
#include "journal.h"

#define LEDGER_LIMIT 400U
#define LEDGER_RETENTION_MS 60500ULL
#define LEDGER_CONCURRENCY 3
extern struct journal domain;
extern bool clock_read(uint64_t *);
static bool ledger_load(struct checkpoint *p) { return journal_open(&domain, p); }
static bool ledger_store(const struct checkpoint *p) { return journal_store(&domain, p); }
#include "checkpoint.h"

static struct checkpoint_gate gate;
void budget_init(void) { (void)checkpoint_open(&gate); }
bool budget_charge(uint32_t ms)
{
    if (!checkpoint_reserve(&gate, ms))
        return false;
    /* This fixture assumes zero virtual storage delay. Do not spend any
     * of the 500 ms cutoff margin on the commit itself. */
    if (checkpoint_healthy(&gate) && gate.last_ms == gate.record.written_ms)
        return true;
    checkpoint_finish(&gate);
    return false;
}
bool budget_ok(void) { return checkpoint_healthy(&gate); }
void budget_settle(void) { checkpoint_finish(&gate); }
unsigned pending_count(void) { return gate.pending; }
unsigned charged_ms(void) { return gate.record.debt; }
