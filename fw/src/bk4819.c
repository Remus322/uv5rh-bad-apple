#include "bk4819.h"
#include "at32f421.h"
#include "hal.h"

/* Trimmed from CYBER-5RH v4.6 bk4819.c. Bus timing, init tables and the local Tone1 session sequencing are
 * copied unchanged (hardware-verified). The tone engine at the end drives Tone1 only. */

/* Verified 5RH_BK_V0.14 3-wire SPI pins:
 * SCN = PC13 (active low)
 * SCK = PA2
 * SDA = PA3 (bidirectional, shared with RDA5807 I2C SDA)
 */
static inline void bk_scn(bool h) { gpio_write(GPIOC, 13, h); }
static inline void bk_sck(bool h) { gpio_write(GPIOA, 2, h);  }
static inline void bk_sda(bool h) { gpio_write(GPIOA, 3, h);  }
/* PA3 direction switches, inlined (same register writes and order as gpio_mode() then gpio_pull():
 * CFGR mode first, then PULL). v4.5 called the two HAL helpers (~40 cycles per switch); inlined the
 * read turnaround (MCU still driving SDA after the SCK fall that makes the BK4819 drive bit 15) and
 * the hand-back at the end of a read are a few cycles each. */
static inline void bk_sda_out(void) {
    GPIOA->CFGR = (GPIOA->CFGR & ~(3UL << 6)) | (1UL << 6); /* PA3 output */
    GPIOA->PULL = GPIOA->PULL & ~(3UL << 6);                /* no pull    */
}
static inline void bk_sda_in(void) {
    GPIOA->CFGR = GPIOA->CFGR & ~(3UL << 6);                /* PA3 input  */
    GPIOA->PULL = (GPIOA->PULL & ~(3UL << 6)) | (1UL << 6); /* pull-up    */
}
static inline bool bk_sda_rd(void)  { return gpio_read(GPIOA, 3); }
/* Interrupt safety: while the music plays, the 4 kHz interrupt is the only user of this bus (audio.h) and only
 * uses the atomic SCR/CLR registers (bk_frame(); PA3 is an output between transfers), as do NOR CS and the LEDs. */

/* BK4819 bus half SCK period, in passes of a 2-instruction busy loop (SUBS + taken BNE).
 *
 * Timing budget: no BK4819 datasheet is available here; its sibling BK4811B datasheet gives the
 * same 3-wire MCU interface a maximum of 8 Mbps (62.5 ns half period). Stock 5RH_BK_V0.14 waits
 * ~5 us per edge (delay(5) @ 0x8003382 = 135 passes of SUBS/UXTH/BCS), the open firmware and
 * CYBER v4.0-v4.5 1 us (SysTick hal_delay_us(1), ~1.2 us with the call; tested on the author's radio).
 *
 * One pass costs 3 cycles (zero wait states, branch refill 2) to ~7 cycles (refill from flash
 * with the production 3 wait states, PSR 0x153) at 120 MHz, so BK_HALF_LOOPS = 10 gives a half
 * period of >= 30 cycles = 250 ns even on the fastest possible core (difftest_bk cycle model:
 * shortest SCK half period 358 ns with 0 wait states, 583 ns with 3), i.e. SCK <= 0.9..1.4 MHz,
 * >= 4x under the 8 Mbps family limit even on the fastest assumption, and
 * every edge keeps a full half period (SCN setup before the first SCK, data setup before each
 * rising edge, SCK high time before a read sample, hold before SCN rises, SCN high time after).
 * No SysTick: the bus never disturbs a hal_timer_start_us() one-shot.
 *
 * Too fast shows as: HW-DIAG / splash chip ID not 0x4819, garbage or stuck RSSI / S-meter,
 * wrong or no reception after tuning, TX on the wrong frequency. If so, raise this (e.g. 40 =
 * ~1..2.3 us, back to roughly v4.5 speed) and re-derive BK_TONE1_RAMP_STEP_US.
 * Register access (SCN low): v4.5 ~71-72 us, now 19.3 us (0 WS model) .. 31.8 us (3 WS model). */
#ifndef BK_HALF_LOOPS              /* overridable with -DBK_HALF_LOOPS=n for diagnostic builds */
#define BK_HALF_LOOPS 10U
#endif
_Static_assert(BK_HALF_LOOPS >= 1U, "BK_HALF_LOOPS 0 would loop 2^32 times per edge");

static inline __attribute__((always_inline)) void bk_delay(void) {
    uint32_t n = BK_HALF_LOOPS;
    __asm__ volatile("1:\n\tsubs %0, %0, #1\n\tbne 1b" : "+l"(n) : : "cc", "memory");
}

/* MSB-first shift-out starting at bit 'top': SCK low, set SDA, wait, SCK high (BK4819 samples
 * on the rising edge), wait. Same per-bit waveform as stock @ 0x800985C. */
static void bk_send_bits(uint32_t w, uint32_t top) {
    for (uint32_t mask = top; mask != 0U; mask >>= 1) {
        bk_sck(false);
        bk_sda((w & mask) != 0U);
        bk_delay();
        bk_sck(true);
        bk_delay();
    }
}

/* One bus transaction; write and read share the SCN/SCK framing (same pin sequence as the former
 * separate bk4819_write/bk4819_read bodies, one copy of the code).
 * Write: 24-bit frame 0 | reg[6:0] | val[15:0], then hold, SCN high, SCK low, SCN high time.
 * Read:  8-bit 1 | reg[6:0], release SDA, clock 16 bits in (sampled while SCK is high), SCN high. */
__attribute__((noinline))
static uint16_t bk_xfer(uint8_t reg, uint16_t val, bool rd) {
    bk_sda_out();
    bk_sck(false);
    bk_scn(false);
    bk_delay();
    if (!rd) {
        bk_send_bits(((uint32_t)(reg & 0x7FU) << 16) | val, 1UL << 23);
        bk_delay();
    } else {
        bk_send_bits((uint32_t)reg | 0x80U, 0x80U);
        bk_sck(false);
        bk_sda_in();
        bk_delay();
        for (uint32_t i = 0U; i < 16U; i++) { /* the 16 shifts push the caller's val out */
            bk_sck(true);
            bk_delay();
            val = (uint16_t)((val << 1) | (bk_sda_rd() ? 1U : 0U));
            bk_sck(false);
            bk_delay();
        }
        bk_sda_out();
    }
    bk_scn(true);
    bk_sck(false); /* write: SCK low after SCN; read: already low (no pin change) */
    bk_delay();
    return val;
}

void bk4819_write(uint8_t reg, uint16_t val) {
    (void)bk_xfer(reg, val, false);
}

uint16_t bk4819_read(uint8_t reg) {
    return bk_xfer(reg, 0U, true);
}

/* Packed register-write tables: {reg, val_hi, val_lo} per entry, written in table order.
 * Emits exactly the same bk4819_write() sequence as the equivalent unrolled calls. */
#define BKW(r, v) (uint8_t)(r), (uint8_t)((uint16_t)(v) >> 8), (uint8_t)((v) & 0xFFU)
#define BK_SEQ_N(t) ((uint32_t)(sizeof(t) / 3U))

__attribute__((noinline))
static void bk_write_seq(const uint8_t *p, uint32_t n) {
    while (n-- != 0U) {
        bk4819_write(p[0], (uint16_t)(((uint16_t)p[1] << 8) | p[2]));
        p += 3;
    }
}

/* REG_33 GPIO toggles matching stock 5RH_BK_V0.14 @ 0x8009AE0.
 * Each op byte = GPIO mask | 1 (drive high) or | 0 (drive low); the high byte bit is cleared
 * (0 = output enable). Stock re-reads REG_33 before every toggle; REG_33 is a plain
 * read/write config register, so one read followed by the same chain of RMW results
 * produces the identical REG_33 write sequence with fewer SPI reads.
 */
__attribute__((noinline))
static void bk_gpio_ops(const uint8_t *ops, uint32_t n) {
    uint16_t r33 = bk4819_read(0x33);
    while (n-- != 0U) {
        uint8_t  op   = *ops++;
        uint16_t mask = (uint16_t)(op & 0xFEU);
        r33 &= (uint16_t)~(uint16_t)(mask << 8); /* 0 in high byte = output enable */
        if ((op & 1U) != 0U) r33 |= mask;
        else                 r33 &= (uint16_t)~mask;
        bk4819_write(0x33, r33);
    }
}

/* Exact BK4819 initialization table verified byte-for-byte from 5RH_BK_V0.14 @ 0x8008BF0 */
static const uint8_t k_init_a[] = {
    BKW(0x37, 0x1D0F),
    /* AGC Gain Table */
    BKW(0x13, 0x03BE), BKW(0x12, 0x037B), BKW(0x11, 0x027B), BKW(0x10, 0x007A),
    BKW(0x14, 0x0019), BKW(0x49, 0x2A38), BKW(0x7B, 0x8420), BKW(0x19, 0x1041),
    BKW(0x2A, 0x4F18),
    /* Internal RF filter coefficients (REG_09) */
    BKW(0x09, 0x006F), BKW(0x09, 0x106B), BKW(0x09, 0x2067), BKW(0x09, 0x3062),
    BKW(0x09, 0x4050), BKW(0x09, 0x5047), BKW(0x09, 0x603A), BKW(0x09, 0x702C),
    BKW(0x09, 0x8041), BKW(0x09, 0x9037), BKW(0x09, 0xA025), BKW(0x09, 0xB017),
    BKW(0x09, 0xC0E4), BKW(0x09, 0xD0CB), BKW(0x09, 0xE0B5), BKW(0x09, 0xF09F),
    BKW(0x21, 0x06D8), BKW(0x72, 0x3065), BKW(0x5C, 0x5665), BKW(0x5D, 0x0F00),
};
static const uint8_t k_init_b[] = {
    BKW(0x74, 0xFA02), BKW(0x44, 0x8F88), BKW(0x45, 0x3201), BKW(0x7D, 0xE952),
    BKW(0x48, 0xB3BF), BKW(0x1F, 0x5454), BKW(0x3E, 0xA037), BKW(0x77, 0x88EF),
    BKW(0x4F, 0x3732), BKW(0x26, 0x13A0),
};
static const uint8_t k_init_c[] = {
    BKW(0x34, 0x0200), BKW(0x36, 0x007F), /* PA off */
};
static const uint8_t k_gpio2_off = 0x04U;

/* RF switches all off (stock "OFF" row: TX UHF, TX VHF, RX UHF, RX VHF driven low). The TX rows of the
 * CYBER table are not present in this firmware. */
static const uint8_t k_band_off[4] = { 0x10U, 0x08U, 0x40U, 0x20U };

__attribute__((noinline))
static void bk_r30(uint16_t first, uint16_t mode) {
    bk4819_write(0x30, first);
    bk4819_write(0x30, mode);
}

void bk4819_init(void) {
    bk4819_write(0x00, 0x8000);
    hal_delay_ms(2);
    bk4819_write(0x00, 0x0000);
    bk_write_seq(k_init_a, BK_SEQ_N(k_init_a));

    uint16_t r40 = bk4819_read(0x40);
    bk4819_write(0x40, (uint16_t)((r40 & 0xE000U) | 0x14D2U));

    bk_write_seq(k_init_b, BK_SEQ_N(k_init_b));
    bk_gpio_ops(&k_gpio2_off, 1U);
    bk_write_seq(k_init_c, BK_SEQ_N(k_init_c));   /* PA off: REG_34 0x0200, REG_36 0x007F */
    bk_gpio_ops(k_band_off, 4U);
    bk4819_write(0x30, 0x0000);                    /* every block off (no RX, no TX) */
    bk4819_write(0x47, 0x6040);                    /* AF output muted */
    bk_rx_idle();
}

/* v1.1: put the BK4819 into exactly the state the CYBER firmware has when its (hardware-verified) boot chime
 * starts: RX on 146.52 MHz FM with the AF output muted, RX VHF front end. v1.0 started the tone session from
 * "init, every block off" (REG_37 0x1D0F, no RX chain) and the radio stayed completely silent. Register
 * sequence copied from the CYBER v4.6 trace (apply_vfo_rx() at boot). Receive only: nothing here can transmit
 * (REG_30 0xBFF1 = RX, REG_33 0x0020 = RX VHF switch, PA stays off). */
static const uint8_t k_rx_idle[] = {
    BKW(0x37, 0x1F0F), BKW(0x30, 0x0000), BKW(0x38, 0x9260), BKW(0x39, 0x00DF), BKW(0x43, 0x2248),
    BKW(0x2B, 0xC000), BKW(0x3D, 0x2AAB), BKW(0x73, 0x0000), BKW(0x13, 0x03BE), BKW(0x7E, 0x0000),
    BKW(0x78, 0x5C56), BKW(0x28, 0x0000), BKW(0x31, 0x0000), BKW(0x24, 0x8A7F), BKW(0x3F, 0x0800),
    BKW(0x30, 0x0200), BKW(0x30, 0xBFF1), BKW(0x33, 0x0000), BKW(0x33, 0x0000), BKW(0x33, 0x0000),
    BKW(0x33, 0x0020), BKW(0x47, 0x6040), BKW(0x51, 0x0000),
};

void bk_rx_idle(void) {
    bk_write_seq(k_rx_idle, BK_SEQ_N(k_rx_idle));
}

void bk4819_sleep(void) {
    bk4819_write(0x36, 0x007F);
    bk_gpio_ops(k_band_off, 4U);
    bk4819_write(0x30, 0x0000);
    bk4819_write(0x37, 0x1D00);
}

/* ------------------------------------------------------------------------------------------------
 * Tone engine on the local speaker: Tone1 only (Tone2 is inaudible in this audio route, measured on the radio).
 * REG_70: [15] Tone1 enable, [14:8] Tone1 gain, [7] Tone2 enable, [6:0] Tone2 gain (both always 0 here).
 * REG_71 = Tone1 word (Hz x 10.32444), REG_72 = Tone2 word: 0 while the speaker is on.
 * Session = CYBER tone_session_start(0, local): speaker off, words + REG_70 before the REG_30 reset, REG_30
 * 0x0000 -> 0x0302 (AF DAC + DISC + TX DSP: the tone generators, no PLL/VCO, no PA gain, no mic), REG_47 0x6240
 * (tone out for RX, full REG_48 gain), REG_48 0xB3BF, tone registers re-written, 16 ms AFOUT bias settle, PB7 on,
 * 12 ms PA wake-up. Tone1 idles (BK_IDLE_WORD, gain 1, enabled) from here until PB7 is off again. */
#define BK_REG30_LOCAL_TONE 0x0302U
#define BK_AF_TONE_OUT      0x6240U
#define BK_AF_GAIN          0xB3BFU

#define BK_F71(word) (0x710000UL | (word))
#define BK_F70(gain) (0x708000UL | ((uint32_t)(gain) << 8))        /* Tone1 always enabled */

static struct {
    uint32_t f71, f70;   /* next frames: reg << 16 | value */
    uint32_t c71, c70;   /* frames on the chip */
    bool     open;
} s_snd;

/* Tone1 idle, Tone2 off (the init value of REG_72 is a tone, 0x3065). Only with PB7 off. */
static void bk_tone_idle(void) {
    s_snd.f71 = s_snd.c71 = BK_F71(BK_IDLE_WORD);
    s_snd.f70 = s_snd.c70 = BK_F70(BK_IDLE_GAIN);
    bk4819_write(0x71, (uint16_t)s_snd.c71);
    bk4819_write(0x72, 0x0000);
    bk4819_write(0x70, (uint16_t)s_snd.c70);
}

void bk_snd_open(void) {
    if (s_snd.open) return;
    hal_set_speaker(false);                 /* 1. PA muted while the BK4819 enters tone mode */
    bk_tone_idle();                         /* 2. words + REG_70 BEFORE the REG_30 reset */
    bk_r30(0x0000U, BK_REG30_LOCAL_TONE);   /* 3. REG_30 reset, local tone mode (never a TX value) */
    bk4819_write(0x47, BK_AF_TONE_OUT);     /* 4. tone out via the full-gain RX audio chain */
    bk4819_write(0x48, BK_AF_GAIN);
    bk_tone_idle();                         /* 5. re-write them after REG_30 */
    hal_delay_ms(16U);                      /* 6. AFOUT DC bias (and the switch-on click) settles before PB7 */
    hal_set_speaker(true);
    hal_delay_ms(12U);                      /*    PA wake-up before any gain ramp */
    s_snd.open = true;
}

int32_t bk_scale_gain(uint32_t g) {
    uint32_t s = (g * BA_GAIN_SCALE + 64U) >> 7;
    if (s == 0U) s = BK_IDLE_GAIN;
    return (int32_t)((s > 127U) ? 127U : s);
}

/* One write frame with the same edges and waits as bk_xfer(), but without any data dependent branch. real = false:
 * the same instructions with empty pin masks, i.e. a pause of exactly one frame without touching a pin. */
__attribute__((noinline))
static void bk_frame(uint32_t frame, bool real) {
    const uint32_t scn = (uint32_t)real << 13, sck = (uint32_t)real << 2, sda = (uint32_t)real << 3;
    GPIOA->CLR = sck;
    GPIOC->CLR = scn;
    bk_delay();
    frame <<= 8;
    for (uint32_t i = 24U; i != 0U; i--) {
        GPIOA->CLR = sck;
        GPIOA->SCR = sda << ((~frame >> 31) << 4);          /* upper half = clear */
        bk_delay();
        GPIOA->SCR = sck;
        bk_delay();
        frame <<= 1;
    }
    bk_delay();
    GPIOC->SCR = scn;
    GPIOA->CLR = sck;
    bk_delay();
}

void bk_tone_prepare(uint32_t word, uint32_t gain) {
    s_snd.f71 = BK_F71(word);
    s_snd.f70 = BK_F70(gain);
}

/* REG_71 at a fixed delay after the call, REG_70 one frame later, whether or not REG_71 had to be written. */
void bk_tone_commit(void) {
    uint32_t w = s_snd.f71 ^ s_snd.c71, g = s_snd.f70 ^ s_snd.c70;
    if ((w | g) == 0U) return;
    bk_frame(s_snd.f71, w != 0U);
    if (g != 0U) bk_frame(s_snd.f70, true);
    s_snd.c71 = s_snd.f71;
    s_snd.c70 = s_snd.f70;
}

bool bk_tone_idling(void) {
    return s_snd.c71 == BK_F71(BK_IDLE_WORD) && s_snd.c70 == BK_F70(BK_IDLE_GAIN);
}

void bk_snd_close(void) {
    if (!s_snd.open) return;
    hal_set_speaker(false);                 /* 1. PB7 off with Tone1 idling (audio_stop() left it so); the generator */
    hal_delay_ms(24U);                      /*    is only switched off once the amplifier is dead */
    bk4819_write(0x71, 0x0000);             /* 2. tones off, REG_72 back to its init value */
    bk4819_write(0x72, 0x3065);
    bk4819_write(0x70, 0x0000);
    bk4819_write(0x47, 0x6040);             /*    AF muted, REG_30 reset -> all off (the pre-session state) */
    bk4819_write(0x48, BK_AF_GAIN);
    bk_r30(0x0000U, 0x0000U);
    s_snd.open = false;
}
