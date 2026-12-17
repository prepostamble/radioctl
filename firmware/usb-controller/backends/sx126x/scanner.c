// SPDX-License-Identifier: GPL-2.0-only
#include "scanner.h"

#include <stddef.h>

#ifndef CONTROLLER_TCXO_MS
#define CONTROLLER_TCXO_MS 5
#endif
#if CONTROLLER_TCXO_MS < 1 || CONTROLLER_TCXO_MS > 75
#error CONTROLLER_TCXO_MS must be between 1 and 75
#endif

enum {
    IRQ_RX = 1 << 1, IRQ_PREAMBLE = 1 << 2, IRQ_HEADER = 1 << 4,
    IRQ_BAD_HEADER = 1 << 5, IRQ_CRC = 1 << 6, IRQ_CAD = 1 << 7,
    IRQ_ACTIVITY = 1 << 8, IRQ_TIMEOUT = 1 << 9,
};
#define IRQ_MASK (IRQ_RX | IRQ_PREAMBLE | IRQ_HEADER | IRQ_BAD_HEADER | IRQ_CRC | \
                  IRQ_CAD | IRQ_ACTIVITY | IRQ_TIMEOUT)

enum {
    DISABLED, RESET_LOW, BOOT_WAIT, INITIALIZE, CHANGE_MODE,
    SELECT, IMAGE_CAL, FREQUENCY, MODULATION, PACKET_PARAMS, SYNC_WORD,
    CAD_PARAMS, START, CAD, CHECK_RX, HOLD, CHECK_FIXED, CONTINUOUS, CLEAR_IRQ, BUFFER_STATUS,
    PACKET_STATUS, READ_PAYLOAD, VERIFY_PAYLOAD, ACQUIRE_EXPIRED, ABORT_RX, STOP_HOLD,
    RTC_STOP, RTC_READ, RTC_CLEAR, DIAGNOSE, BACKOFF, IDLE,
};

FW_STORAGE struct scan_profile scan_profiles[SCAN_PROFILES + 1];
FW_STORAGE struct radio_packet scan_packet;
FW_PARAM struct scan_summary scan_summary;
uint8_t scan_fault;
SCAN_FLAG scan_packet_pending;
SCAN_FLAG scan_mode;
SCAN_FLAG scan_ready;
SCAN_FLAG scan_enabled;

static FW_FAST uint8_t state;
static FW_FAST uint8_t slot;
static FW_FAST uint8_t applied = 0xff;
static FW_FAST uint8_t band;
static FW_FAST uint8_t cad_guard;
static FW_PARAM uint8_t init_offset;
static SCAN_FLAG clock_retry;
static FW_FAST uint8_t irq_state;
static FW_PARAM uint8_t offset;
static FW_FAST uint8_t cursor;
static FW_PARAM uint8_t sync_hi;
static FW_PARAM uint8_t sync_lo;
static FW_FAST uint8_t last_op;
uint8_t scan_rssi;
static SCAN_FLAG change;
static SCAN_FLAG timed_rx;
static SCAN_FLAG preamble_seen;
static SCAN_FLAG header_seen;
static SCAN_FLAG busy_wait;
SCAN_FLAG scan_rssi_pending;
SCAN_FLAG scan_rssi_valid;
static FW_PARAM uint8_t frame[9];
/* Every SPI read sends at most four bytes. Keep its reply above that
 * prefix so RTC_CLEAR can still reuse the triggering register address. */
#define reply (frame + 6)
static FW_FAST uint16_t irq;
static const FW_STORAGE struct scan_profile * FW_FAST selected_profile;
static const FW_STORAGE struct scan_profile * FW_FAST applied_profile;
static FW_FAST uint32_t now;
static FW_FAST uint32_t deadline;
static FW_PARAM uint32_t busy_at;
static FW_FAST uint32_t cad_at;
static FW_FAST uint32_t irq_at;
/* SELECT/START and detection/HOLD use this timestamp at disjoint times. */
static FW_FAST uint32_t phase_started_at;
uint8_t execution, execution_done = CTL_PENDING;
static uint8_t result = CTL_PENDING;
uint16_t execution_flags;
FW_PARAM uint32_t execution_tick, execution_switch_us, execution_cad_us, execution_rx_ready_us;
FW_PARAM uint32_t execution_occupied_us;
FW_PARAM uint16_t execution_drops, execution_coalesced;
static FW_STORAGE struct scan_profile cached_profile;
FW_PARAM uint32_t packet_tick;
FW_PARAM int16_t packet_rssi_half, packet_signal_half;
FW_PARAM int8_t packet_snr_quarter;

static void finish_execution(uint8_t outcome)
{
    if (execution) {
        execution_done = result == CTL_PENDING ? outcome : result;
        execution = 0;
        result = CTL_PENDING;
        scan_mode = false;
    }
}

void execute_radio(uint8_t operation)
{
    execution = operation;
    execution_done = result = CTL_PENDING;
    execution_flags = 0;
    scan_rssi_valid = false;
    execution_switch_us = execution_cad_us = execution_rx_ready_us = execution_occupied_us = 0;
    scan_mode = operation == CTL_ACQUIRE;
    scan_ready = false;
    change = true;
}

void preserve_applied_profile(uint8_t slot_index)
{
    if (applied == slot_index) {
        const FW_STORAGE uint8_t *src = (const FW_STORAGE uint8_t *)applied_profile;
        FW_STORAGE uint8_t *dst = (FW_STORAGE uint8_t *)&cached_profile;
        uint8_t count = sizeof(cached_profile);
        do {
            *dst++ = *src++;
        } while (--count);
        applied_profile = &cached_profile;
        applied = SCAN_FIXED + 1;
    }
}

void cancel_radio(void)
{
    if (execution) {
        result = CTL_CANCELLED;
        change = true;
    }
}

uint8_t radio_state(void)
{
    if (!scan_enabled)
        return CTL_DISABLED_STATE;
    if (scan_fault)
        return CTL_FAULT_STATE;
    if (!execution)
        return state == IDLE ? CTL_IDLE : CTL_STARTING;
    if (!scan_ready)
        return CTL_STARTING;
    return scan_mode ? CTL_ACQUIRING : CTL_RECEIVING;
}

#ifdef FW_FAST_MATH
#include FW_FAST_MATH
#else
static bool due(uint32_t time)
{
    return (int32_t)(now - time) >= 0;
}

static uint32_t milliseconds_us(uint16_t milliseconds)
{
    return (uint32_t)milliseconds * 1000;
}

static uint32_t pll_steps(FW_FAST uint32_t frequency_hz)
{
    FW_FAST uint16_t remaining = frequency_hz >> 16;
    FW_FAST uint32_t steps = frequency_hz << 16;
    uint8_t bits;

    /* PLL steps are Hz * 2^14 / 15625. The top 16 bits of every
     * supported frequency are below 15625. Shift the remaining 16 input
     * bits and 14 zeroes out of steps as the quotient enters its low end. */
    for (bits = 30; bits; --bits) {
        remaining = (remaining << 1) | (steps >> 31);
        steps <<= 1;
        if (remaining >= 15625) {
            remaining -= 15625;
            steps |= 1;
        }
    }
    return steps + (remaining >= 7813);
}

#endif

#ifndef CTL_FIXED_IMAGE_FREQ1
static uint8_t image_band(uint32_t frequency_hz)
{
    uint32_t next = 864000000UL;
    uint8_t band = 53;

    /* 850 MHz is in band 53. The supported range spans bands 53 through 58. */
    while (frequency_hz >= next) {
        next += 16000000UL;
        ++band;
    }
    return band;
}
#endif

static void send(uint8_t op, FW_PARAM uint8_t length, FW_PARAM uint8_t received)
{
    last_op = op;
    frame[0] = op;
    scan_io_spi(frame, length, reply, received);
}

static void read_reply(uint8_t op, FW_PARAM uint8_t length)
{
    frame[1] = 0;
    send(op, 2, length);
}

static void mode(uint8_t command, FW_PARAM uint8_t config)
{
    frame[1] = config;
    send(command, 2, 0);
}

static void clear_irq(uint16_t flags)
{
    frame[1] = HI(flags);
    frame[2] = LO(flags);
    send(0x02, 3, 0);
}

static uint16_t read_flags(uint8_t op)
{
    read_reply(op, 2);
    return ((uint16_t)reply[0] << 8) | reply[1];
}

static void radio_off(void)
{
    scan_io_rxen(false);
    scan_io_reset(false);
    scan_ready = false;
    scan_rssi_pending = false;
    applied = 0xff;
    band = 0;
}

static void deadline_after(FW_PARAM uint32_t interval)
{
    deadline = now + interval;
}

static void backoff(void)
{
    radio_off();
    deadline_after(1000000UL);
    state = BACKOFF;
    ++scan_recoveries;
    result = CTL_FAILED;
    finish_execution(CTL_FAILED);
}

static void fail(uint8_t op)
{
    scan_fault = op;
    scan_ready = false;
    state = DIAGNOSE;
}

static void reset(void)
{
    scan_io_rxen(false);
    scan_io_reset(false);
    deadline_after(2000UL);
    state = RESET_LOW;
    busy_wait = false;
    init_offset = 0;
    timed_rx = false;
}

static void initialize(void)
{
    /* Low nibble is the command length. High nibble is the reply length. */
    static const FW_ROM uint8_t commands[] = {
        2, 0x80, 0,                          /* STBY_RC */
        5, 0x97, 2, 0, 0, 0,                 /* 1.8 V TCXO */
        3, 0x07, 0, 0,                       /* Clear POR errors */
        2, 0x80, 1,                          /* Check 32 MHz reference */
        0x11, 0xc0,                          /* GetStatus */
        2, 0x80, 0,
        2, 0x89, 0x7f,                       /* Full calibration */
        0x22, 0x17, 0,                       /* GetDeviceErrors */
        2, 0x8a, 1,                          /* LoRa packet type */
        0x12, 0x11, 0,                       /* GetPacketType */
        0x14, 0x1d, 7, 0x36, 0,              /* IQ polarity erratum read */
        4, 0x0d, 7, 0x36, 0,                 /* Set standard IQ bit */
        0x24, 0x1d, 7, 0x40, 0,              /* Read sync control nibbles */
        2, 0x93, 0x30,                       /* STBY_XOSC fallback */
        9, 0x08, HI(IRQ_MASK), LO(IRQ_MASK), HI(IRQ_MASK), LO(IRQ_MASK), 0, 0, 0, 0,
    };
    const FW_ROM uint8_t * FW_PARAM command = commands + init_offset;
    uint8_t op;
    FW_PARAM uint8_t length;
    FW_PARAM uint8_t received;
    uint8_t i;
    uint16_t startup;

    if (init_offset >= sizeof(commands)) {
        scan_fault = 0;
        state = CHANGE_MODE;
        return;
    }
    length = *command++;
    received = length >> 4;
    length &= 15;
    init_offset += length + 1;
    op = *command;
    for (i = 1; i < length; ++i)
        frame[i] = command[i];
    if (op == 0x97) {
        startup = (clock_retry ? 75U : CONTROLLER_TCXO_MS) * 64U;
        frame[3] = HI(startup);
        frame[4] = LO(startup);
    } else if (op == 0x0d) {
        frame[3] = reply[0] | 4;
    }
    send(op, length, received);
    if (op == 0xc0 && (reply[0] & 0x70) != 0x30)
        goto clock_fault;
    if (op == 0x17) {
        scan_device_errors = ((uint16_t)reply[0] << 8) | reply[1];
        if (scan_device_errors)
            goto clock_fault;
    }
    if (op == 0x11 && reply[0] != 1)
        fail(0x11);
    if (op == 0x1d && received == 2) {
        sync_hi = reply[0] & 15;
        sync_lo = reply[1] & 15;
    }
    return;

clock_fault:
    if (clock_retry) {
        fail(last_op);
    } else {
        clock_retry = true;
        reset();
    }
}

#define occupy(duration) (execution_occupied_us += (duration))


static void finish(uint8_t next)
{
    if (irq_state == HOLD)
        occupy(irq_at - phase_started_at);
    state = next;
}

/* Valid half-kHz values are 125, 250, 500 (0x1f4) and 1000 (0x3e8). */
static uint8_t bandwidth_index(uint16_t half_khz)
{
    uint8_t high = HI(half_khz);

    return high ? (high >> 1) + 2 : LO(half_khz) != 125;
}

/* Scale by 2^SF / (BW / 62500). A symbol lasts this factor times 16 us. */
static uint32_t scale_rx_time(FW_FAST uint32_t units)
{
    const FW_STORAGE struct radio_profile * FW_FAST phy = &selected_profile->phy;
    return units << (phy->spreading_factor - bandwidth_index(phy->bandwidth_half_khz));
}

static uint32_t preamble_grace(void)
{
    /* Allow a full preamble plus sync, delimiter and explicit header. The
     * cap keeps extended custom preambles within the acquisition limits. */
    FW_FAST uint32_t units = scale_rx_time((uint32_t)selected_profile->phy.preamble_symbols + 16);

    if (units > 3750000UL)
        return 3750000UL;
    return units;
}

static uint8_t radio_guard(const FW_STORAGE struct scan_profile * FW_PARAM p)
{
    static const FW_ROM uint8_t normal_guard[] = {5, 5, 9, 17, 33, 65};

    /* In 1024 ms units, allow 16 ms * 2^SF for payload and preamble,
     * plus 1024 ms for acquisition. SF7 and SF8 share a guard value
     * to allow reuse of CAD parameters between nearby PHYs. */
    if (HI(p->hold_ms) < 4 && !HI(p->phy.preamble_symbols))
        return normal_guard[p->phy.spreading_factor - 7];

    /* 196.608 s covers the maximum two 60 s stages plus 45.056 s. */
    return 0xc0;
}

static void process_irq(void)
{
    if (execution_flags)
        ++execution_coalesced;
    execution_flags |= irq & IRQ_MASK;
    execution_tick = irq_at;
    if (irq_state == CAD && (irq & IRQ_CAD)) {
        execution_cad_us = irq_at - cad_at;
        occupy(execution_cad_us);
        if (irq & IRQ_ACTIVITY) {

            phase_started_at = irq_at;
            timed_rx = true;
            preamble_seen = false;
            header_seen = false;
            deadline = irq_at + milliseconds_us(selected_profile->hold_ms);
            irq_state = HOLD;
        } else {
            result = CTL_QUIET;
            scan_rssi_pending = false;
            state = SELECT;
            return;
        }
    }
    /* RxDone reports a complete frame. Header errors and timeouts can be
     * left over from an earlier event. CRC errors make the sample unsafe. */
    if ((irq & (IRQ_RX | IRQ_CRC)) == IRQ_RX) {

        if (!scan_packet_pending) {
            finish(BUFFER_STATUS);
            return;
        }

        ++execution_drops;
        if (irq_state == HOLD) {
            result = CTL_DROPPED;
            finish(RTC_STOP);
            return;
        }
    }
    if (irq_state == HOLD) {
        if (irq & (IRQ_BAD_HEADER | IRQ_CRC | IRQ_TIMEOUT)) {
            result = irq & IRQ_BAD_HEADER ? CTL_BAD_HEADER : irq & IRQ_CRC ? CTL_BAD_CRC : CTL_TIMEOUT;

            /* Header errors can leave the receiver waiting for another frame. */
            finish(irq & IRQ_BAD_HEADER ? ABORT_RX : RTC_STOP);
            return;
        }
        if ((irq & IRQ_HEADER) && !header_seen) {
            /* A valid header stops the LoRa timer. Allow at least 640
             * symbols, enough for a full payload even at CR 4/8. */
            deadline = irq_at + milliseconds_us(scale_rx_time(11));
            header_seen = true;
        } else if ((irq & IRQ_PREAMBLE) && !preamble_seen && !header_seen) {
            FW_FAST uint32_t later = irq_at + (preamble_grace() << 4);

            if ((int32_t)(later - deadline) > 0)
                deadline = later;
            preamble_seen = true;
        }
    }
    state = irq_state;
    if (state == HOLD && (irq & IRQ_CAD))
        state = CHECK_RX;
}

/* Compare only the bytes consumed by a particular radio command. */
static bool profile_diff(FW_FAST uint8_t offset, FW_FAST uint8_t length)
{
    const FW_STORAGE uint8_t * FW_FAST next;
    const FW_STORAGE uint8_t * FW_FAST previous;

    if (applied == 0xff)
        return true;
    next = (const FW_STORAGE uint8_t *)selected_profile + offset;
    previous = (const FW_STORAGE uint8_t *)applied_profile + offset;
    do {
        if (*next++ != *previous++)
            return true;
    } while (--length);
    return false;
}

#define SAME_PHY(field) !profile_diff(offsetof(struct radio_profile, field), \
                                      sizeof(((struct radio_profile *)0)->field))

static void configure(void)
{
    const FW_STORAGE struct scan_profile * FW_FAST p = selected_profile;
    FW_FAST uint32_t value;
    uint8_t symbols;
    uint8_t code;

    switch (state++) {
    case FREQUENCY:
        if (SAME_PHY(frequency_hz))
            return;
        value = pll_steps(p->phy.frequency_hz);
        frame[1] = LO(value >> 24);
        frame[2] = LO(value >> 16);
        frame[3] = HI(value);
        frame[4] = LO(value);
        send(0x86, 5, 0);
        return;
    case MODULATION:
        if (SAME_PHY(bandwidth_half_khz) &&
            !profile_diff(offsetof(struct radio_profile, spreading_factor), 2))
            return;
        code = bandwidth_index(p->phy.bandwidth_half_khz);
        frame[1] = p->phy.spreading_factor;
        frame[2] = 3 + code;
        frame[3] = p->phy.coding_rate - 4;
        /* 2^(SF-index) >= 8*125, whose first passing power of two is 1024. */
        frame[4] = p->phy.spreading_factor >= (uint8_t)(10 + code);
        send(0x8b, 5, 0);
        return;
    case PACKET_PARAMS:
        if (SAME_PHY(preamble_symbols))
            return;
        frame[1] = HI(p->phy.preamble_symbols);
        frame[2] = LO(p->phy.preamble_symbols);
        frame[3] = 0;                        /* Explicit header */
        frame[4] = 255;
        frame[5] = 1;                        /* CRC */
        frame[6] = 0;                        /* Standard IQ */
        send(0x8c, 7, 0);
        return;
    case SYNC_WORD:
        if (SAME_PHY(sync_word))
            return;
        frame[1] = 0x07;
        frame[2] = 0x40;
        frame[3] = sync_hi | (p->phy.sync_word & 0xf0);
        frame[4] = sync_lo | (p->phy.sync_word << 4);
        send(0x0d, 5, 0);
        return;
    case CAD_PARAMS:
        if (slot == SCAN_FIXED)
            return;
        frame[5] = radio_guard(p);
        if (frame[5] == cad_guard &&
            !profile_diff(offsetof(struct scan_profile, symbols), 3))
            return;
        cad_guard = frame[5];
        code = 0;
        for (symbols = p->symbols; symbols > 1; symbols >>= 1)
            ++code;
        frame[1] = code;
        frame[2] = p->peak;
        frame[3] = p->minimum;
        frame[4] = 1;                        /* CAD_RX */
        frame[6] = frame[7] = 0;
        send(0x88, 8, 0);
        return;
    }
}

/* Cold start only. Operational resets take the recovery path, retaining
 * committed profiles. The board starts with reset asserted and RF off. */
void scan_init(void)
{
    scan_enabled = scan_io_enabled();
    if (scan_enabled) {
        now = scan_io_now();
        reset();
    }
}

void scan_tick(void)
{
    uint8_t count;
    SCAN_FLAG expired;

    now = scan_io_now();
    scan_enabled = scan_io_enabled();
    if (!scan_enabled) {
        if (state != DISABLED) {
            radio_off();
            state = DISABLED;
        }
        result = CTL_DISABLED;
        finish_execution(CTL_DISABLED);
        return;
    }
    if (state == DISABLED || state == BACKOFF) {
        if (state == DISABLED || due(deadline)) {
            clock_retry = false;
            reset();
        }
        return;
    }
    if (state == RESET_LOW) {
        if (due(deadline)) {
            scan_io_reset(true);
            deadline_after(10000UL);
            state = BOOT_WAIT;
        }
        return;
    }
    if (state == BOOT_WAIT) {
        if (due(deadline))
            state = INITIALIZE;
        return;
    }
    if (scan_io_busy()) {
        if (!busy_wait) {
            busy_wait = true;
            busy_at = state == CAD ? deadline : now + 200000UL;
        } else if (due(busy_at)) {
            /* A stuck BUSY precludes reading the fault registers. */
            scan_fault = last_op;
            backoff();
        }
        return;
    }
    busy_wait = false;

    if (change && ((state >= SELECT && state <= STOP_HOLD &&
        (state < BUFFER_STATUS || state > VERIFY_PAYLOAD))
        || state == IDLE
        ))
        state = CHANGE_MODE;

    if (state >= FREQUENCY && state <= CAD_PARAMS) {
        configure();
        return;
    }

    switch (state) {
    case INITIALIZE:
        initialize();
        break;
    case CHANGE_MODE:
        mode(0x80, 1);
        change = false;
        state = STOP_HOLD;
        /* Clear pending IRQs in the next step, after standby has taken effect. */
        break;
    case SELECT:
        phase_started_at = now;
        if (!execution || result != CTL_PENDING) {
            finish_execution(CTL_CANCELLED);
            scan_io_rxen(false);
            scan_ready = false;
            state = IDLE;
            break;
        }
        slot = scan_mode ? 0 : SCAN_FIXED;
        selected_profile = &scan_profiles[slot];
        state = applied == slot ? START : IMAGE_CAL;
        break;
    case IMAGE_CAL:
#ifdef CTL_FIXED_IMAGE_FREQ1
        count = 1;
#else
        count = image_band(selected_profile->phy.frequency_hz);
#endif
        if (band == count) {
            state = FREQUENCY;
            break;
        }
        if (band != (count | 0x80)) {
            band = count | 0x80;
            mode(0x80, 0);
            break;
        }
        band = count;
#ifdef CTL_FIXED_IMAGE_FREQ1
        frame[1] = CTL_FIXED_IMAGE_FREQ1;
        frame[2] = CTL_FIXED_IMAGE_FREQ2;
#else
        /* Convert the band to 4 MHz register units after clearing the
         * pending bit. Raw SX1262 image calibration bytes exceed 0x80. */
        count <<= 2;
        frame[1] = count - 1;
        frame[2] = count + 5;
#endif
        send(0x98, 3, 0);
        state = FREQUENCY;
        break;
    case START:
        applied = slot;
        applied_profile = selected_profile;
        scan_io_rxen(true);
        (void)scan_io_irq();
        if (slot == SCAN_FIXED) {
            frame[1] = frame[2] = frame[3] = 255;
            send(0x82, 4, 0);
            state = CHECK_FIXED;
            break;
        } else {
            cad_at = scan_io_now();
            execution_switch_us = cad_at - phase_started_at;
            send(0xc5, 1, 0);
            /* 16 symbols at the slowest supported PHY take about 1.05 s. */
            deadline = cad_at + 1400000UL;
            state = CAD;
        }
        scan_ready = true;
        break;
    case CHECK_FIXED:
    case CHECK_RX:
        /* CAD_RX switches in hardware. Read status after BUSY releases to
         * record when RX was observed. Continuous RX requires confirmation. */
        send(0xc0, 1, 1);
        if ((reply[0] & 0x70) != 0x50) {
            if (state == CHECK_FIXED)
                fail(0x82);
            else
                state = HOLD;
            break;
        }
        if (state == CHECK_FIXED) {
            scan_ready = true;
            state = CONTINUOUS;
        } else {
            execution_rx_ready_us = scan_io_now() - phase_started_at;
            state = HOLD;
        }
        break;
    case CAD:
    case HOLD:
    case CONTINUOUS:
        expired = state != CONTINUOUS && due(deadline);
        /* Drain an IRQ before declaring a host watchdog expiration, even
         * if the DIO1 notification failed. */
        if (scan_io_irq() || expired) {
            irq_at = now;
            irq = read_flags(0x12);
            if (HI(irq) > HI(0x03ff)) {
                fail(0x12);
                break;
            }
            if (irq) {
                irq_state = state;
                state = CLEAR_IRQ;
                break;
            }
        }
        if (expired) {
            if (state == HOLD) {
                if (!header_seen) {
                    state = ACQUIRE_EXPIRED;
                    break;
                }

                occupy(now - phase_started_at);
            }
            fail(state == CAD ? 0xc5 : 0x82);
        } else if (scan_rssi_pending && state != CAD) {
            read_reply(0x15, 1);
            scan_rssi = reply[0];
            scan_rssi_pending = false;
            scan_rssi_valid = true;
        }
        break;
    case CLEAR_IRQ:
        clear_irq(irq);
        process_irq();
        break;
    case BUFFER_STATUS:
        read_reply(0x13, 2);
        scan_packet.length = reply[0];
        offset = reply[1];
        cursor = 0;
        state = PACKET_STATUS;
        break;
    case PACKET_STATUS:
        read_reply(0x14, 3);
        packet_tick = irq_at;
        packet_rssi_half = -(int16_t)reply[0];
        packet_snr_quarter = (int8_t)reply[1];
        packet_signal_half = -(int16_t)reply[2];
        state = READ_PAYLOAD;
        break;
    case READ_PAYLOAD:
        count = scan_packet.length - cursor;
        if (count > 16)
            count = 16;
        if (count) {
            frame[1] = offset + cursor;
            frame[2] = 0;
            frame[0] = last_op = 0x1e;
            scan_io_spi(frame, 3, scan_packet.payload + cursor, count);
            cursor += count;
        }
        if (cursor == scan_packet.length)
            state = VERIFY_PAYLOAD;
        break;
    case VERIFY_PAYLOAD:
        if (irq_state != HOLD && scan_io_irq()) {
            read_reply(0x12, 2);
            if (reply[1] & IRQ_RX) {
                /* A newer frame may have replaced the FIFO metadata. */

                ++execution_drops;
                state = CONTINUOUS;
                break;
            }
        }
        scan_packet_pending = true;
        if (irq_state == HOLD && result == CTL_PENDING)
            result = CTL_FRAME;
        state = irq_state == HOLD ? RTC_STOP : CONTINUOUS;
        break;
    case STOP_HOLD:
        clear_irq(0x03ff);
        state = timed_rx ? RTC_STOP : SELECT;
        break;
    case RTC_STOP:
        /* Datasheet §15.3.2. Stop the RTC and clear any pending timed-RX
         * event before arming CAD again. Do this only after an RX hold. */
        frame[1] = 9;
        frame[2] = 2;
        frame[3] = 0;
        send(0x0d, 4, 0);
        state = RTC_READ;
        break;
    case RTC_READ:
        frame[1] = 9;
        frame[2] = 0x44;
        frame[3] = 0;
        send(0x1d, 4, 1);
        state = RTC_CLEAR;
        break;
    case RTC_CLEAR:
        frame[3] = reply[0] | 2;
        send(0x0d, 4, 0);
        timed_rx = false;
        state = SELECT;
        break;
    case ACQUIRE_EXPIRED:
        /* A header or preamble can arrive after the empty IRQ snapshot. */
        if (scan_io_irq()) {
            state = HOLD;
            break;
        }

        occupy(now - phase_started_at);
        result = CTL_ACQUISITION_EXPIRED;
        /* fall through */
    case ABORT_RX:
        mode(0x80, 1);
        state = STOP_HOLD;
        break;
    case DIAGNOSE:
        scan_device_errors = read_flags(0x17);
        backoff();
        break;
    }
}


void scan_request_rssi(void)
{
    scan_rssi_pending = scan_ready;
    scan_rssi_valid = false;
}

#if CTL_HAS_TX
bool radio_tx_profile_ready(void)
{
    static const FW_ROM struct radio_profile tx_phy = {
        RADIO_TX_FREQUENCY_HZ, 250, RADIO_DEFAULT_PREAMBLE_SYMBOLS, 7, 5, 0x12,
    };
    const FW_STORAGE uint8_t *current = (const FW_STORAGE uint8_t *)&scan_profiles[SCAN_FIXED].phy;
    const FW_ROM uint8_t *expected = (const FW_ROM uint8_t *)&tx_phy;
    uint8_t bytes = offsetof(struct radio_profile, sync_word) + 1;

    if (!scan_ready || scan_mode)
        return false;
    do {
        if (*current++ != *expected++)
            return false;
    } while (--bytes);
    return true;
}

bool radio_tx_release(void)
{
    if (!radio_tx_profile_ready() || state != CONTINUOUS)
        return false;
    scan_ready = false;
    state = DISABLED;
    band = 0;
    applied = 0xff;
    return true;
}
#endif
