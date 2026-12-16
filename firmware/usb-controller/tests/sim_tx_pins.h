// SPDX-License-Identifier: GPL-2.0-only
/* Observe the production bit-banged TX path, one rising edge at a time.
 * The RX simulator still supplies the scanner's SPI and clock functions. */
bool P1_4, P1_5, P1_6, P1_7, P3_0, P3_1, P3_3, P3_4;
uint8_t SPI0_CTRL, SCON, SCON1, PWM_CTRL, P1_MOD_OC, P1_DIR_PU, P3_MOD_OC, P3_DIR_PU;
static uint8_t captured[257], transfer[257], packet_len;
static unsigned captured_length, bits, launches, elapsed;
static bool wrote;

void delayMicroseconds(unsigned us)
{
    if (P3_0) {
        /* NSS released. A complete WriteBuffer must be one transaction. */
        assert(us == 2 && bits && bits % 8 == 0);
        unsigned size = bits / 8;
        switch (transfer[0]) {
        case 0x8c:
            assert(size == 7 && transfer[4] && transfer[5] == 1);
            packet_len = transfer[4];
            wrote = false;
            break;
        case 0x0e:
            assert(!wrote && !transfer[1] && size == 2U + packet_len);
            memcpy(captured, transfer, size);
            captured_length = size;
            wrote = true;
            break;
        case 0x83:
            assert(wrote && P3_3 && !P3_4 && P1_1 && tx_policy_pending());
            assert(size == 4 && !memcmp(transfer, (uint8_t[]){0x83, 0, 0x70, 0x80}, 4));
            ++launches;
            elapsed = 0;
            break;
        }
        bits = 0;
        return;
    }
    if (!P3_1)
        return;
    unsigned offset = bits / 8, bit = bits % 8;
    assert(offset < sizeof(transfer));
    if (!bit)
        transfer[offset] = 0;
    transfer[offset] |= (uint8_t)(P1_7 << (7 - bit));
    uint8_t response = 0;
    if (offset == 1 && transfer[0] == 0xc0)
        response = 0x24; /* standby */
    if (offset == 3 && transfer[0] == 0x12)
        response = 1;    /* TxDone */
    P1_6 = (response >> (7 - bit)) & 1;
    ++bits;
}

void delay(uint32_t ms)
{
    assert(P3_3 && !P3_4 && P1_1);
    clock_offset_ms += ms;
    elapsed += ms;
    if (tx_fail) {
        if (elapsed == 500)
            tx_fail = false; /* withhold TxDone until the host cuts off */
    } else if (elapsed >= 401) {
        P3_2 = true;
    }
}
