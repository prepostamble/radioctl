// SPDX-License-Identifier: GPL-2.0-only
#pragma once
/* Only the fixed envelope validated by the target generator. */
uint8_t tx_policy_estimate(uint8_t length)
{
    /* Last payload length for each consecutive 10 ms charge starting at 3.
     * SF7/BW125, CR4/5, explicit header, CRC, DE=0, preamble=8.
     * ceil(((81 + 20*ceil((8*PL+16)/28))*256 us + 4000 us) / 10000 us).
     * The exhaustive host test checks every entry independently. */
    static const FW_ROM uint8_t last[] = {
        1, 5, 12, 19, 26, 33, 40, 47, 54, 61, 68, 75, 82,
        89, 96, 103, 110, 117, 124, 131, 138, 145, 148, 155, 162, 169,
        176, 183, 190, 197, 204, 211, 218, 225, 232, 239, 246, 253, 255,
    };
    uint8_t i = 0;
    if (!length)
        return 0;
    while (length > last[i])
        ++i;
    return i + 3;
}
