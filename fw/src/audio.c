#include "audio.h"
#include "bk4819.h"
#include "hal.h"
#include "image.h"
#include "nors.h"

/* Single-producer / single-consumer ring over the stream bytes: byte p of the stream lives at ring[p % AU_RING].
 * The main loop writes head, the interrupt writes pos; bytes [pos, head) are valid and never overwritten. The rate is
 * fixed (2 ticks = 5 bytes), so the interrupt derives pos from the clock: when data is late it just moves on, and the
 * main loop then continues loading at pos. The interrupt cannot be preempted by the main loop: the only ordering
 * needed is "data before head" and "state before mode" on the main side (AU_BARRIER, one core).
 * 2 KB = 409 ms. Pieces start at multiples of AU_PIECE: they never wrap. */
#define AU_RING     2048U
#define AU_PIECE    256U
#define AU_LEDS     16U      /* LED events waiting in RAM */
#define AU_RAMP     8        /* gain steps per 0.5 ms when starting and stopping: 16 per ms (CYBER) */
#define AU_BARRIER() __asm__ volatile("" ::: "memory")
_Static_assert((AU_RING & (AU_RING - 1U)) == 0U && (AU_RING % AU_PIECE) == 0U, "ring geometry");

enum { AU_OFF, AU_RUN, AU_STOP };

static struct {
    /* shared (test/emu_harness.py reads head, pos, mode, len) */
    volatile uint32_t head;     /* main: stream bytes below this are loaded */
    volatile uint32_t pos;      /* interrupt: first stream byte still needed */
    volatile uint8_t  mode;     /* main: OFF -> RUN -> STOP; interrupt: STOP -> OFF once silent */
    volatile uint8_t  led_head, led_tail;                   /* LED queue: written by main / interrupt */
    uint32_t len;               /* stream bytes */
    /* main loop */
    uint32_t addr;              /* NOR address of stream byte 0 */
    uint32_t led_addr, led_left;
    /* interrupt (main only while mode == AU_OFF) */
    bool     starved, interp;
    uint32_t n_ticks;
    uint32_t slot0;             /* hal slot number (250 us) of tick 0 */
    uint32_t word[2];           /* [0] the tick that is playing, [1] the next one */
    int32_t  gain[2];
    int32_t  cap;               /* gain limit: rises from idle after a start or a gap */
    uint32_t led_q[AU_LEDS];
    uint8_t  ring[AU_RING];
} s_au;

/* Test/diagnostic counters since power-on (read by test/run_tests.py through the ELF symbol). */
volatile struct {
    uint32_t underruns;         /* times the data of a tick was not in the ring */
    uint32_t lost_ticks;        /* ticks played as silence because of that */
} g_au_dbg __attribute__((used));

void audio_open(const audio_src_t *src) {
    audio_stop();
    s_au.addr = src->addr;
    s_au.n_ticks = src->n_ticks;
    s_au.len = (src->n_ticks + 1U) / 2U * 5U;
    s_au.head = 0U;
    s_au.pos = 0U;
    s_au.led_addr = src->led_addr;
    s_au.led_left = src->led_len / 4U;
    s_au.led_head = s_au.led_tail = 0U;
    s_au.starved = false;
    s_au.interp = src->interp;
    s_au.word[0] = s_au.word[1] = BK_IDLE_WORD;
    s_au.gain[0] = s_au.gain[1] = BK_IDLE_GAIN;
    s_au.cap = BK_IDLE_GAIN;
    audio_service();
}

__attribute__((noinline))       /* test hook: the harness reads t0 at the entry */
void audio_start(uint32_t t0_ms) {
    s_au.slot0 = t0_ms * 4U;
    AU_BARRIER();
    s_au.mode = AU_RUN;
}

__attribute__((noinline))       /* test hook: the harness skips it to provoke an underrun */
void audio_service(void) {
    for (;;) {
        uint32_t head = s_au.head, pos = s_au.pos;
        if (head < pos) head = pos & ~(AU_PIECE - 1U);      /* late: skip what the interrupt has already passed */
        if (head >= s_au.len || head + AU_PIECE - pos > AU_RING) break;
        uint32_t n = s_au.len - head;
        if (n > AU_PIECE) n = AU_PIECE;
        nor_read(s_au.addr + head, &s_au.ring[head & (AU_RING - 1U)], n);
        AU_BARRIER();
        s_au.head = head + n;
    }
    while (s_au.led_left != 0U && (uint8_t)(s_au.led_head - s_au.led_tail) < AU_LEDS) {
        uint8_t b[4];
        nor_read(s_au.led_addr, b, 4U);
        s_au.led_addr += 4U;
        s_au.led_left--;
        s_au.led_q[s_au.led_head % AU_LEDS] = rd_le32(b);
        AU_BARRIER();
        s_au.led_head++;
    }
}

__attribute__((noinline))       /* test hook */
void audio_stop(void) {
    s_au.len = 0U;                                          /* audio_service(): nothing more to load */
    s_au.led_left = 0U;
    if (s_au.mode == AU_OFF) return;
    s_au.mode = AU_STOP;
    while (s_au.mode != AU_OFF) (void)hal_millis();
}

/* ------------------------------------------------------------------ interrupt side */
static uint32_t au_byte(uint32_t pos) { return s_au.ring[pos & (AU_RING - 1U)]; }

/* Tick t of the stream: 20 bits, word >> 3 in bits 12..0, gain in bits 19..13. False: not loaded yet. */
static bool au_unpack(uint32_t t, uint32_t *v) {
    uint32_t p = (t >> 1) * 5U;
    s_au.pos = p;
    if (p + 5U > s_au.head) return false;
    *v = (t & 1U) ? (au_byte(p + 2U) >> 4) | (au_byte(p + 3U) << 4) | (au_byte(p + 4U) << 12)
                  : au_byte(p) | (au_byte(p + 1U) << 8) | ((au_byte(p + 2U) & 15U) << 16);
    return true;
}

/* LED events up to `ms` after frame 0: {time in ms : 24, red : 1, green : 1}, each one the complete LED state. */
static void au_leds(uint32_t ms) {
    uint32_t e = 0U;
    bool due = false;
    while (s_au.led_tail != s_au.led_head && (s_au.led_q[s_au.led_tail % AU_LEDS] & 0xFFFFFFUL) <= ms) {
        e = s_au.led_q[s_au.led_tail % AU_LEDS];
        s_au.led_tail++;
        due = true;
    }
    if (due) hal_set_leds((e & (1UL << 24)) != 0U, (e & (1UL << 25)) != 0U);
}

/* Works out tick t (the next one): the stream's values as they are, or the way back to idle when there are none. */
static void au_next(int32_t t) {
    uint32_t v = 0U;
    bool play = false;
    if (s_au.mode == AU_RUN && t >= 0 && (uint32_t)t < s_au.n_ticks) {
        play = au_unpack((uint32_t)t, &v);
        if (!play) {
            if (!s_au.starved) g_au_dbg.underruns++;
            g_au_dbg.lost_ticks++;
        }
        s_au.starved = !play;
    }
    uint32_t w = s_au.word[0];
    int32_t  g = s_au.gain[0];
    if (play) {
        s_au.cap += AU_RAMP;
        if (s_au.cap > 127) s_au.cap = 127;
        w = (v & 0x1FFFU) << 3;
        g = bk_scale_gain((v >> 13) & 0x7FU);
        if (g > s_au.cap) g = s_au.cap;
    } else {                                                /* end, stop or data late: fade on the last pitch, idle */
        if (g == BK_IDLE_GAIN) w = BK_IDLE_WORD;
        g = (g > AU_RAMP + BK_IDLE_GAIN) ? g - AU_RAMP : BK_IDLE_GAIN;
        s_au.cap = g;
    }
    if (w == 0U) w = BK_IDLE_WORD;                          /* not a legal stream: never stop the generator */
    s_au.word[1] = w;
    s_au.gain[1] = g;
}

/* Gain for the half of a tick that borders on `side`. */
static uint32_t au_mix(int32_t g, int32_t side) {
    return (uint32_t)(s_au.interp ? (3 * g + side + 2) >> 2 : g);      /* >= 1, as g and side are */
}

/* TMR6 interrupt, every 250 us; slot = its running number. Even slots start a tick (word and gain), odd slots only
 * move the gain (interp). The registers of a slot were prepared by the previous call and are written first, so they
 * always reach the chip at the same delay after the timer; the rest of the call prepares the next slot. Kept out of
 * line: the emulator finds the millisecond counter through the literal pool of TMR6_GLOBAL_IRQHandler, which
 * therefore must not reference this file's data. */
__attribute__((noinline))
void hal_tick_hook(uint32_t slot) {
    if (s_au.mode == AU_OFF) return;
    bk_tone_commit();
    int32_t d = (int32_t)(slot - s_au.slot0);
    if ((d & 1) != 0) {
        bk_tone_prepare(s_au.word[1], au_mix(s_au.gain[1], s_au.gain[0]));
        s_au.word[0] = s_au.word[1];
        s_au.gain[0] = s_au.gain[1];
        return;
    }
    if (s_au.mode == AU_RUN) {
        if (d >= 0) au_leds((uint32_t)d >> 2);
    } else if (bk_tone_idling()) {                          /* stopped, and idle is on the chip */
        hal_set_leds(false, false);
        s_au.mode = AU_OFF;
        return;
    }
    au_next(d / 2 + 1);                                     /* d is even */
    bk_tone_prepare(s_au.word[0], au_mix(s_au.gain[0], s_au.gain[1]));
}
