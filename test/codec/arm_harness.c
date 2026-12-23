/* Bare-metal harness for measuring vdec.c on the Cortex-M4 model (Unicorn): the image is mapped at IMG_BASE. */
#include <stdint.h>
#include <stdbool.h>
#include "../../fw/src/vdec.h"
#define IMG_BASE 0x60000000UL
static uint32_t pos;
void nors_open(uint32_t addr) { pos = addr; }
uint8_t nors_byte(void) { return *(volatile const uint8_t *)(IMG_BASE + (pos++ - 0x010000UL)); }
void nors_refill_hook(void) {}
uint8_t fb[128 * 20], rc[128];
__attribute__((used)) void h_init(uint32_t voff, uint32_t len, uint32_t w, uint32_t h) {
    vdec_init(0x010000UL + voff, len, (uint16_t)w, (uint16_t)h);
}
__attribute__((used)) int h_next(void) { return vdec_next(fb, rc); }
void *memset(void *d, int c, unsigned n) { uint8_t *p = d; while (n--) *p++ = (uint8_t)c; return d; }
void *memcpy(void *d, const void *s, unsigned n) { uint8_t *p = d; const uint8_t *q = s; while (n--) *p++ = *q++; return d; }
__attribute__((used, section(".entry"))) void _start(void) { for (;;) {} }
