// SPDX-License-Identifier: GPL-2.0-only
/* SDCC specialization for this scanner translation unit. */
static bool due(uint32_t time) __naked
{
    (void)time;
    /* Test the sign bit of the wrapped 32-bit difference in registers. */
    __asm
        mov     r7, a
        clr     c
        mov     a, _now
        subb    a, dpl
        mov     a, (_now + 1)
        subb    a, dph
        mov     a, (_now + 2)
        subb    a, b
        mov     a, (_now + 3)
        subb    a, r7
        rlc     a
        cpl     c
        clr     a
        rlc     a
        mov     dpl, a
        ret
    __endasm;
}
static uint32_t milliseconds_us(uint16_t milliseconds) __naked
{
    (void)milliseconds;
    __asm
        mov     r7, dph
        mov     a, dpl
        mov     b, #250
        mul     ab
        mov     dpl, a
        mov     r6, b
        mov     a, r7
        mov     b, #250
        mul     ab
        add     a, r6
        mov     dph, a
        clr     a
        addc    a, b
        mov     b, a

        mov     r6, #0
        mov     r7, #2
00001$:
        clr     c
        mov     a, dpl
        rlc     a
        mov     dpl, a
        mov     a, dph
        rlc     a
        mov     dph, a
        mov     a, b
        rlc     a
        mov     b, a
        mov     a, r6
        rlc     a
        mov     r6, a
        djnz    r7, 00001$
        ret
    __endasm;
}
static uint32_t pll_steps(uint32_t frequency_hz) __naked
{
    (void)frequency_hz;
    /* 30 shifts of the input tail and zero padding into the remainder,
     * with the quotient entering the low bit. SDCC's long ABI is
     * A:B:DPH:DPL, and the return uses that same order. */
    __asm
        mov     r5, a
        mov     r4, b
        mov     r3, dph
        mov     r2, dpl
        mov     r1, #0
        mov     r0, #0
        mov     r7, #30
00001$:
        clr     c
        mov     a, r0
        rlc     a
        mov     r0, a
        mov     a, r1
        rlc     a
        mov     r1, a
        mov     a, r2
        rlc     a
        mov     r2, a
        mov     a, r3
        rlc     a
        mov     r3, a
        mov     a, r4
        rlc     a
        mov     r4, a
        mov     a, r5
        rlc     a
        mov     r5, a
        ; Remainder minus 15625 (0x3d09).
        clr     c
        mov     a, r4
        subb    a, #0x09
        mov     r6, a
        mov     a, r5
        subb    a, #0x3d
        jc      00002$
        mov     r5, a
        mov     a, r6
        mov     r4, a
        inc     r0
00002$:
        djnz    r7, 00001$
        ; Round up when remainder >= 7813 (0x1e85). Carry from the
        ; subtract is inverted into the low quotient byte.
        clr     c
        mov     a, r4
        subb    a, #0x85
        mov     a, r5
        subb    a, #0x1e
        cpl     c
        clr     a
        addc    a, r0
        mov     dpl, a
        clr     a
        addc    a, r1
        mov     dph, a
        clr     a
        addc    a, r2
        mov     b, a
        clr     a
        addc    a, r3
        ret
    __endasm;
}
