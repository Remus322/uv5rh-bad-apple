/* PLACEHOLDER video decoder (only built by build.ps1 -Stub): the video stream is raw
 * uncompressed 1-bit frames, h rows x (w/8) bytes each, MSB = leftmost pixel, 1 = white.
 * Same API as the real decoder (SPEC); used by the synthetic test images in test/. */
#include "vdec.h"
#include "nors.h"

static struct {
    uint32_t left;      /* stream bytes not yet consumed */
    uint16_t stride, h;
} s_vd;

void vdec_init(uint32_t nor_addr, uint32_t len, uint16_t w, uint16_t h) {
    nors_open(nor_addr);
    s_vd.left = len;
    s_vd.stride = (uint16_t)(w / 8U);
    s_vd.h = h;
}

bool vdec_next(uint8_t *fb, uint8_t *row_changed) {
    uint32_t fsz = (uint32_t)s_vd.stride * s_vd.h;
    if (fsz == 0U || s_vd.left < fsz) return false;
    s_vd.left -= fsz;
    for (uint32_t r = 0; r < s_vd.h; r++) {
        uint8_t ch = 0U;
        for (uint32_t i = 0; i < s_vd.stride; i++) {
            uint8_t b = nors_byte();
            ch |= (uint8_t)(b ^ *fb);
            *fb++ = b;
        }
        row_changed[r] = (ch != 0U) ? 1U : 0U;
    }
    return true;
}
