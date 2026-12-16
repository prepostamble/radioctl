// SPDX-License-Identifier: BSD-3-Clause-Clear
/*
 * The Clear BSD License
 * Copyright Semtech Corporation 2021. All rights reserved.
 *
 * Redistribution and use in source and binary forms, with or without
 * modification, are permitted (subject to the limitations in the disclaimer
 * below) provided that the following conditions are met:
 *     * Redistributions of source code must retain the above copyright
 *       notice, this list of conditions and the following disclaimer.
 *     * Redistributions in binary form must reproduce the above copyright
 *       notice, this list of conditions and the following disclaimer in the
 *       documentation and/or other materials provided with the distribution.
 *     * Neither the name of the Semtech corporation nor the
 *       names of its contributors may be used to endorse or promote products
 *       derived from this software without specific prior written permission.
 *
 * NO EXPRESS OR IMPLIED LICENSES TO ANY PARTY'S PATENT RIGHTS ARE GRANTED BY
 * THIS LICENSE. THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND
 * CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT
 * NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A
 * PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL SEMTECH CORPORATION BE
 * LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
 * CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
 * SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
 * INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
 * CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
 * ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
 * POSSIBILITY OF SUCH DAMAGE.
 */
#include "board.h"
#include "radio_rx.h"
#include "sx126x.h"
#include "sx126x_regs.h"


#ifdef CONTROLLER_TX
#ifdef CONTROLLER_UK_TX
#include "tx_policy.h"
#ifndef CONTROLLER_SCAN
#error UK policy requires the radioctl scanner integration
#endif
#endif
enum radio_opcode {
    CLEAR_IRQ_STATUS = 0x02,
    SET_DIO_IRQ_PARAMS = 0x08,
    WRITE_REGISTER = 0x0d,
    WRITE_BUFFER = 0x0e,
    GET_IRQ_STATUS = 0x12,
    READ_REGISTER = 0x1d,
    SET_STANDBY = 0x80,
    SET_TX = 0x83,
    SET_PACKET_PARAMS = 0x8c,
    SET_TX_PARAMS = 0x8e,
    SET_PA_CONFIG = 0x95,
    GET_STATUS = 0xc0,
};

#define LOW_BYTE(value) ((uint8_t)(value))
#define HIGH_BYTE(value) ((uint8_t)((value) >> 8))
#define TX_IRQS (SX126X_IRQ_TX_DONE | SX126X_IRQ_TIMEOUT)
#ifdef CONTROLLER_UK_TX
/* 255 bytes at the fixed PHY take 399.616 ms before ramp margin. */
#define TX_RADIO_TIMEOUT_MS 450UL
#else
#define TX_RADIO_TIMEOUT_MS 200UL
#define TX_HOST_TIMEOUT_MS 300UL
/* Count whole bursts that could overlap either end of a rolling hour. */
#if ((3600000UL + TX_HOST_TIMEOUT_MS) / RADIO_TX_QUIET_MS + 1) * TX_HOST_TIMEOUT_MS > 36000UL
#error TX timing exceeds the UK 1 percent duty cycle budget
#endif
#endif
#define TX_RADIO_TIMEOUT_TICKS (TX_RADIO_TIMEOUT_MS * 64UL)
#if TX_RADIO_TIMEOUT_MS >= TX_HOST_TIMEOUT_MS
#error Radio timeout must precede host cutoff
#endif

#ifdef CONTROLLER_SCAN
static bool radio_write_standby_command(const uint8_t *command, board_command_size_t length)
{
    static const __code uint8_t get_status[] = {GET_STATUS};
    __pdata uint8_t status;
    const uint8_t standby = SX126X_CHIP_MODE_STBY_RC << SX126X_CHIP_MODES_POS;

    if (!board_radio_transfer(command, length, NULL, 0) ||
        !board_radio_transfer(get_status, sizeof(get_status), &status, 1))
        return false;
    status &= SX126X_CHIP_MODES_MASK | SX126X_CMD_STATUS_MASK;
    return status == (standby | (SX126X_CMD_STATUS_RFU << SX126X_CMD_STATUS_POS)) ||
           status == (standby | (SX126X_CMD_STATUS_DATA_AVAILABLE << SX126X_CMD_STATUS_POS));
}

static bool tx_packet_params(uint8_t payload_length)
{
    uint8_t command[] = {SET_PACKET_PARAMS, 0, RADIO_DEFAULT_PREAMBLE_SYMBOLS,
                         SX126X_LORA_PKT_EXPLICIT, payload_length, 1, 0};

    return radio_write_standby_command(command, sizeof(command));
}

#else
bool radio_write_standby_command(const uint8_t *command, board_command_size_t length);
bool radio_write_lora_packet_params(uint16_t preamble_symbols, uint8_t payload_length);
#define tx_packet_params(length) radio_write_lora_packet_params(RADIO_DEFAULT_PREAMBLE_SYMBOLS, (length))
#endif

#ifdef CONTROLLER_SCAN
bool radio_transmit(uint8_t *frame, uint8_t length)
#else
bool radio_transmit(const uint8_t *payload, uint8_t length)
#endif
{
    static const __code uint8_t tx_setup[] = {
        2, SET_STANDBY, SX126X_STANDBY_CFG_RC,
#ifdef CONTROLLER_SCAN
        /* Establish the fixed TX PHY with checked commands independently of
         * the scanner's incremental RX configuration. */
#ifdef CONTROLLER_UK_TX
        5, 0x86, 0x36, 0x58, 0x66, 0x66,
#else
        5, 0x86, 0x36, 0x41, 0x99, 0x9a,
#endif
        5, 0x8b, 7, 4, 1, 0,
        5, WRITE_REGISTER, 0x07, 0x40, 0x14, 0x24,
#endif
        /* SX1262 nominal PA configuration and a fixed 0 dBm request. */
        5, SET_PA_CONFIG, 0x04, 0x07, 0, 1,
        3, SET_TX_PARAMS, 0, SX126X_RAMP_200_US,
        9, SET_DIO_IRQ_PARAMS, HIGH_BYTE(TX_IRQS), LOW_BYTE(TX_IRQS),
           HIGH_BYTE(TX_IRQS), LOW_BYTE(TX_IRQS), 0, 0, 0, 0,
        3, CLEAR_IRQ_STATUS, HIGH_BYTE(SX126X_IRQ_ALL), LOW_BYTE(SX126X_IRQ_ALL),
    };
    static const __code uint8_t read_mod[] = {READ_REGISTER, HIGH_BYTE(SX126X_REG_TX_MODULATION),
                                              LOW_BYTE(SX126X_REG_TX_MODULATION), 0};
    static const __code uint8_t send[] = {
        SET_TX, LOW_BYTE(TX_RADIO_TIMEOUT_TICKS >> 16), HIGH_BYTE(TX_RADIO_TIMEOUT_TICKS),
        LOW_BYTE(TX_RADIO_TIMEOUT_TICKS),
    };
    static const __code uint8_t get_irq[] = {GET_IRQ_STATUS, 0};
    uint8_t write_mod[] = {WRITE_REGISTER, HIGH_BYTE(SX126X_REG_TX_MODULATION),
                            LOW_BYTE(SX126X_REG_TX_MODULATION), 0};
#ifndef CONTROLLER_SCAN
    uint8_t frame[2 + RADIO_TX_MAX_PAYLOAD];
#endif
    uint8_t irq[2];
    uint8_t i;
    uint8_t step_length;
    uint32_t started;
    bool started_tx, sent = false;

#ifdef CONTROLLER_UK_TX
    if (!tx_policy_pending())
        return false;
#endif
    if (!RADIO_ENABLED || !RADIO_NRESET ||
        length == 0 ||
#if RADIO_TX_MAX_PAYLOAD < 255
        length > RADIO_TX_MAX_PAYLOAD ||
#endif
        !radio_tx_release())
        return false;

    RADIO_RXEN = 0;
    for (i = 0; i < sizeof(tx_setup); i += step_length) {
        step_length = tx_setup[i++];
        if (!radio_write_standby_command(tx_setup + i, step_length))
            goto reset;
    }
    if (!board_radio_transfer(read_mod, sizeof(read_mod), &write_mod[3], 1))
        goto reset;

    /* Semtech's 125 kHz LoRa modulation workaround preserves the other bits. */
    write_mod[3] |= 0x04;
    frame[0] = WRITE_BUFFER;
    frame[1] = 0;
#ifndef CONTROLLER_SCAN
    for (i = 0; i < length; ++i)
        frame[i + 2] = payload[i];
#endif
    if (!radio_write_standby_command(write_mod, sizeof(write_mod)) ||
        !tx_packet_params(length) ||
        !radio_write_standby_command(frame, length + 2) ||
        RADIO_DIO1 || !RADIO_ENABLED)
        goto reset;

    started = millis();
    RADIO_TXEN = 1;
    started_tx = board_radio_transfer(send, sizeof(send), NULL, 0);
    if (started_tx)
        while (!RADIO_DIO1 && RADIO_ENABLED &&
               (uint32_t)(millis() - started) < TX_HOST_TIMEOUT_MS)
            delay(1);
    RADIO_TXEN = 0;
#ifdef CONTROLLER_UK_TX
    {
        const uint32_t elapsed = millis() - started;
        tx_rf_ms = elapsed < UINT16_MAX ? (uint16_t)elapsed : UINT16_MAX;
    }
#endif
    if (started_tx && RADIO_DIO1 && RADIO_ENABLED &&
        board_radio_transfer(get_irq, sizeof(get_irq), irq, sizeof(irq)))
        sent = (irq[1] & LOW_BYTE(SX126X_IRQ_TX_DONE)) &&
               !(irq[0] & HIGH_BYTE(SX126X_IRQ_TIMEOUT));

reset:
    RADIO_TXEN = 0;
    RADIO_NRESET = 0;
    return sent;
}
#endif
