#ifndef AUDIO_H
#define AUDIO_H

#include <stdint.h>
#include <stdbool.h>

/* Player for the BATS3 stream and the LED track (SPEC). The stream holds one pitch + gain pair for Tone1 per 0.5 ms
 * tick; pitch and amplitude are steered so fast that the one generator sounds like several instruments, so every
 * value goes to the chip unchanged and at a constant delay after its timer tick. The main loop copies the stream
 * from NOR into a RAM ring (audio_service()), the TMR6 interrupt plays it (hal_tick_hook(), audio.c).
 * interp: the gain moves in two steps per tick, (3 g[k] + g[k-1] + 2) / 4 and 250 us later (3 g[k] + g[k+1] + 2) / 4,
 * at least 1 (weaker synthesis images; reference: tools/polysynth.py render3(interp=True)).
 * From audio_start() until audio_stop() returns, only that interrupt may touch the BK4819 bus; the speaker session
 * (bk_snd_open()) must be open. All functions here are called from the main loop only. */
typedef struct {
    uint32_t addr;       /* NOR address of the packed ticks (after the BATS3 header) */
    uint32_t n_ticks;
    uint32_t led_addr;   /* NOR address of the LED events */
    uint32_t led_len;    /* bytes, 0 = no LED track */
    bool     interp;
} audio_src_t;

void audio_open(const audio_src_t *src);   /* fills the ring */
void audio_start(uint32_t t0_ms);          /* tick k is applied at hal_millis() == t0_ms + k / 2; t0_ms >= now + 2 */
void audio_service(void);                  /* tops the ring up from NOR; cheap when it is full */
void audio_stop(void);                     /* ramps to idle (<= 10 ms), LEDs off, then frees the bus */

#endif /* AUDIO_H */
