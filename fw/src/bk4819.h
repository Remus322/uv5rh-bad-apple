#ifndef BK4819_H
#define BK4819_H

#include <stdint.h>
#include <stdbool.h>

/* BK4819 driver for the Bad Apple player: bus, stock init (PA off, RF switches off), power-down and a tone engine on
 * the LOCAL speaker only (Tone1 = REG_71, gain in REG_70).
 * There is deliberately no TX code in this file: no bk4819_set_tx, no TX REG_30 values, no TX band GPIO
 * rows, no REG_36 write other than PA off. */

/* Volume: the stream's REG_70 gains (0..127) are multiplied by BA_GAIN_SCALE / 128 (128 = as arranged). */
#if defined(BA_GAIN_MAX) || defined(BA_DUAL_TONE)
#error "BA_GAIN_MAX and BA_DUAL_TONE are gone: use BA_GAIN_SCALE (128 = full); there is only one voice"
#endif
#ifndef BA_GAIN_SCALE
#define BA_GAIN_SCALE 128U
#endif

void     bk4819_write(uint8_t reg, uint16_t val);
uint16_t bk4819_read(uint8_t reg);
void     bk4819_init(void);    /* stock init table, PA off (REG_36 0x007F), RF switches off, REG_30 0, AF muted */
void     bk_rx_idle(void);     /* v1.1: CYBER boot RX state (146.52 MHz FM, AF muted, RX VHF): tones need it */
void     bk4819_sleep(void);   /* PA off, switches off, REG_30 0, REG_37 0x1D00 (power down) */

/* Speaker session. open/close are blocking (~30 ms, pop-free PB7 sequencing, CYBER §4 rules 1-4), main loop only,
 * with the music stopped (audio_stop()). */
void     bk_snd_open(void);
void     bk_snd_close(void);

/* Switching the generator on or off is a loud click (measured on the radio, test/calib/RADIO.md), so it runs from
 * before the speaker amplifier goes on until after it is off. Silence is this state: 30 Hz, which the speaker cannot
 * reproduce, at gain 1. */
#define BK_IDLE_WORD 312U
#define BK_IDLE_GAIN 1
/* Tone1, from the 4 kHz interrupt (audio.c): prepare() stores the next state (word and gain are never 0), commit()
 * writes what changed: REG_71, then REG_70, each always at the same delay after the call. */
int32_t  bk_scale_gain(uint32_t g);
void     bk_tone_prepare(uint32_t word, uint32_t gain);
void     bk_tone_commit(void);
bool     bk_tone_idling(void);   /* the idle state is what the chip has now */

#endif /* BK4819_H */
