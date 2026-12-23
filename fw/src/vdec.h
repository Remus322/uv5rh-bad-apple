/* vdec - BAV1 1-bit video decoder for the Bad Apple player (format: tools/CODEC.md).
 * Reads the stream sequentially through nors_open()/nors_byte(). Static RAM: ~2.3 KB (see vdec.c). */
#ifndef VDEC_H
#define VDEC_H

#include <stdbool.h>
#include <stdint.h>

/* Start decoding the stream at NOR address nor_addr, len bytes, frames w x h (w % 8 == 0, w <= 160, h <= 128).
 * The first vdec_next() clears fb to black before decoding frame 0. Call again to restart from frame 0. */
void vdec_init(uint32_t nor_addr, uint32_t len, uint16_t w, uint16_t h);

/* Decode the next frame into fb (h rows of w/8 bytes, MSB = leftmost pixel, bit 1 = white), updated in place: fb must
 * hold the previous frame (as left by the last call). row_changed[0..h-1] is set to 1 for rows that differ from the
 * previous frame, else 0. Returns false at the end of the stream or on a corrupt/overrun stream (fb then undefined). */
bool vdec_next(uint8_t *fb, uint8_t *row_changed);

/* Optional extra (not in SPEC API): byte span of the changes of row y in the last decoded frame, valid when
 * row_changed[y] == 1: bytes [x0, x1) of the row differ from the previous frame (pixels 8*x0 .. 8*x1-1). */
void vdec_row_span(uint16_t y, uint8_t *x0, uint8_t *x1);

#endif
