/* vdec - BAV1 1-bit video decoder (format and model: tools/CODEC.md; Python reference: tools/vcodec.py).
 *
 * One adaptive binary range coder (LZMA-style, 16-bit probabilities, adaptation shift 5) over the whole video.
 * Per frame: EOS, SKIP, INV flags; then per band of 8 rows one CHANGED flag per 8x8 tile (context: left, above,
 * same tile in the previous frame) followed by the pixels of the changed tiles of the band in raster order, each
 * coded with a 10-bit context (5 causal pixels of the new frame + 5 pixels of the previous frame).
 *
 * The previous frame is fb itself (decoded in place). Five padded line buffers hold the rows the context needs:
 * new row y-1 (N1), old rows y-1, y, y+1 (OM, OC, ON) and the row being decoded (CU).
 * Static RAM: probabilities 2,070 B + line buffers 140 B + context words 88 B + tile flags 64 B + spans 256 B + ~16 B.
 * Worst case (every tile changed): 19,200 coded pixels at 160x120, ~25 instructions each (see CODEC.md).
 */
#include "vdec.h"
#include "nors.h"

#define VD_MAXW   160
#define VD_MAXWB  (VD_MAXW / 8)
#define VD_MAXH   128
#define VD_TH     8
#define VD_PSH    5
#define VD_NPIX   1024
#define VD_TOP    (1UL << 24)
#define VD_LB     (VD_MAXWB + 8)       /* 4 pad bytes on each side: data at [4, 4 + wb) */

enum { C_EOS = VD_NPIX, C_SKIP, C_INV, C_TILE, VD_NPROB = C_TILE + 8 };

static struct {
    uint32_t range, code, left;
    uint16_t p[VD_NPROB];
    uint32_t tprev[(VD_MAXH + VD_TH - 1) / VD_TH];   /* previous frame's tile flags, bit tx per band */
    uint8_t lb[5][VD_LB];
    uint8_t span[VD_MAXH][2];
    uint8_t wb, h, first, ok;
} s;

static uint8_t rd(void) {
    if (s.left == 0) { s.ok = 0; return 0; }
    s.left--;
    return nors_byte();
}

static inline __attribute__((always_inline)) unsigned rc_bit(uint32_t *pr, uint32_t *pc, uint16_t *pp) {
    uint32_t r = *pr, c = *pc;
    while (r < VD_TOP) { r <<= 8; c = (c << 8) | rd(); }
    uint32_t p = *pp, bound = (r >> 16) * p;
    unsigned b;
    if (c < bound) { r = bound; *pp = (uint16_t)(p + ((65536UL - p) >> VD_PSH)); b = 0; }
    else { r -= bound; c -= bound; *pp = (uint16_t)(p - (p >> VD_PSH)); b = 1; }
    *pr = r; *pc = c;
    return b;
}

static unsigned bit(unsigned ctx) { return rc_bit(&s.range, &s.code, &s.p[ctx]); }

void vdec_init(uint32_t nor_addr, uint32_t len, uint16_t w, uint16_t h) {
    uint32_t i;
    s.ok = 0;
    s.first = 1;
    s.wb = (uint8_t)(w / 8);
    s.h = (uint8_t)h;
    for (i = 0; i < VD_NPROB; i++) s.p[i] = 32768;
    for (i = 0; i < sizeof s.tprev / sizeof s.tprev[0]; i++) s.tprev[i] = 0;
    for (i = 0; i < sizeof s.lb; i++) (&s.lb[0][0])[i] = 0;
    if ((w & 7) || w == 0 || w > VD_MAXW || h == 0 || h > VD_MAXH || len < 9) return;
    nors_open(nor_addr);
    s.left = len;
    s.ok = 1;
    if (rd() != 'B' || rd() != 'V' || rd() != 1 || rd() != 0) { s.ok = 0; return; }
    s.code = 0;
    for (i = 0; i < 5; i++) s.code = (s.code << 8) | rd();
    s.range = 0xFFFFFFFFUL;
}

void vdec_row_span(uint16_t y, uint8_t *x0, uint8_t *x1) {
    *x0 = s.span[y][0];
    *x1 = s.span[y][1];
}

/* Bit-interleave table: bit k of v -> bit 2k. Two sources interleaved give, for every pixel position, an adjacent bit
 * pair, so a 3-pixel window of two rows is one 6-bit field (one shift + mask per pixel). */
#define VD_S(v) ((((v) & 1U)) | (((v) & 2U) << 1) | (((v) & 4U) << 2) | (((v) & 8U) << 3) | (((v) & 16U) << 4) | \
                 (((v) & 32U) << 5) | (((v) & 64U) << 6) | (((v) & 128U) << 7))
#define VD_S4(n)  VD_S(n), VD_S(n + 1), VD_S(n + 2), VD_S(n + 3)
#define VD_S16(n) VD_S4(n), VD_S4(n + 4), VD_S4(n + 8), VD_S4(n + 12)
#define VD_S64(n) VD_S16(n), VD_S16(n + 16), VD_S16(n + 32), VD_S16(n + 48)
#if defined(__GNUC__) && !defined(__clang__)
#define VD_O2  __attribute__((optimize("O2", "no-tree-loop-distribute-patterns")))
#else
#define VD_O2
#endif
#define VD_HOT __attribute__((noinline)) VD_O2
static const uint16_t spread[256] = { VD_S64(0U), VD_S64(64U), VD_S64(128U), VD_S64(192U) };

/* Per-row interleaved context words, index bx + 1 (indices 0 and wb + 1 stay 0 = outside the frame):
 * zr[bx + 1] = spread(new row y-1 byte bx) << 1 | spread(old row y byte bx); yr likewise for old rows y-1, y+1. */
static uint16_t zr[VD_MAXWB + 2], yr[VD_MAXWB + 2];

/* Decode bytes [bx0, bx1) of the current row: the hot loop (one call per run of changed tiles).
 * Context of pixel x (CODEC.md): bit 0 N(x-1), 1 N(x-2) [current row]; bits 7..2 = pairs (new row y-1, old row y) at
 * x-1, x, x+1 (x-1 highest); bit 9 old row y-1 at x, bit 8 old row y+1 at x.
 * z: 10 positions (8*bx-1 .. 8*bx+8) x 2 bits; position q at bits 2*(9-q)+1 (new y-1), 2*(9-q) (old y). */
static void VD_HOT dec_run(uint8_t *cu, unsigned bx0, unsigned bx1) {
    uint32_t r = s.range, c = s.code;
    uint16_t *P = s.p;
    unsigned bx;
    for (bx = bx0; bx < bx1; bx++) {
        uint32_t z = ((uint32_t)zr[bx + 1] << 2) | (((uint32_t)zr[bx] & 3U) << 18) | ((uint32_t)zr[bx + 2] >> 14);
        uint32_t yv = (uint32_t)yr[bx + 1] << 8;   /* pixel i: old y-1 at bit 2*(7-i)+9, old y+1 at 2*(7-i)+8 */
        uint32_t cw = cu[bx + 3];                   /* bit 0 = x-1, bit 1 = x-2 */
#define PIX(i) do {                                                                                       \
            uint32_t ctx = (cw & 3U) | (((z >> (14 - 2 * (i))) & 0x3FU) << 2) | ((yv >> (14 - 2 * (i))) & 0x300U); \
            uint16_t *pp = &P[ctx];                                                                       \
            uint32_t p, bound;                                                                            \
            while (r < VD_TOP) { r <<= 8; c = (c << 8) | rd(); }                                          \
            p = *pp;                                                                                      \
            bound = (r >> 16) * p;                                                                        \
            if (c < bound) { r = bound; p += (65536UL - p) >> VD_PSH; cw <<= 1; }                         \
            else { r -= bound; c -= bound; p -= p >> VD_PSH; cw = (cw << 1) | 1U; }                       \
            *pp = (uint16_t)p;                                                                            \
        } while (0)
        PIX(0); PIX(1); PIX(2); PIX(3); PIX(4); PIX(5); PIX(6); PIX(7);
#undef PIX
        cu[bx + 4] = (uint8_t)cw;
    }
    s.range = r;
    s.code = c;
}

/* Copy row y of fb into padded line buffer d (zeros outside the frame). */
static void ld_row(uint8_t *d, const uint8_t *fb, int y) {
    unsigned i, wb = s.wb;
    const uint8_t *src = fb + (unsigned)y * wb;
    if (y < 0 || y >= (int)s.h) { for (i = 0; i < wb; i++) d[i + 4] = 0; }
    else { for (i = 0; i < wb; i++) d[i + 4] = src[i]; }
}

VD_O2 bool vdec_next(uint8_t *fb, uint8_t *row_changed) {
    unsigned wb = s.wb, h = s.h, y, i, ty, nb, inv, valid = 0;
    uint8_t *n1 = s.lb[0], *om = s.lb[1], *oc = s.lb[2], *on = s.lb[3], *cu = s.lb[4], *t;
    uint32_t above = 0;

    if (!s.ok) return false;
    if (s.first) {
        for (i = 0; i < wb * h; i++) fb[i] = 0;
        s.first = 0;
    }
    if (bit(C_EOS)) { s.ok = 0; return false; }
    for (y = 0; y < h; y++) row_changed[y] = 0;
    nb = (h + VD_TH - 1) / VD_TH;
    if (bit(C_SKIP)) {
        for (ty = 0; ty < nb; ty++) s.tprev[ty] = 0;
        return s.ok;
    }
    inv = bit(C_INV);
    if (inv) {
        for (i = 0; i < wb * h; i++) fb[i] ^= 0xFF;
        for (y = 0; y < h; y++) { row_changed[y] = 1; s.span[y][0] = 0; s.span[y][1] = (uint8_t)wb; }
    }
    for (ty = 0, y = 0; ty < nb; ty++) {
        uint32_t flags = 0, prev = s.tprev[ty];
        unsigned tx, left = 0, yend = y + VD_TH;
        for (tx = 0; tx < wb; tx++) {
            left = bit(C_TILE + left + (((above >> tx) & 1U) << 1) + (((prev >> tx) & 1U) << 2));
            flags |= (uint32_t)left << tx;
        }
        s.tprev[ty] = flags;
        above = flags;
        if (yend > h) yend = h;
        if (!flags) { valid = 0; y = yend; continue; }
        if (!valid) {
            /* rows above this band are unchanged in this frame (or outside it): old == new there */
            ld_row(n1, fb, (int)y - 1);
            ld_row(om, fb, (int)y - 1);
            ld_row(oc, fb, (int)y);
            ld_row(on, fb, (int)y + 1);
            valid = 1;
        }
        for (; y < yend; y++) {
            uint8_t *row = fb + y * wb;
            unsigned x0 = 0xFF, x1 = 0;
            for (i = 4; i < wb + 4; i++) cu[i] = oc[i];
            {   /* context words for the bytes the runs touch (+-1) */
                unsigned lo = (unsigned)__builtin_ctz(flags), hi = 32U - (unsigned)__builtin_clz(flags);
                lo = lo ? lo - 1 : 0;
                hi = hi < wb ? hi + 1 : wb;
                for (i = lo; i < hi; i++) {
                    zr[i + 1] = (uint16_t)((spread[n1[i + 4]] << 1) | spread[oc[i + 4]]);
                    yr[i + 1] = (uint16_t)((spread[om[i + 4]] << 1) | spread[on[i + 4]]);
                }
            }
            tx = 0;
            while (tx < wb) {
                unsigned e;
                if (!((flags >> tx) & 1U)) { tx++; continue; }
                for (e = tx + 1; e < wb && ((flags >> e) & 1U); e++) {}
                dec_run(cu, tx, e);
                for (i = tx; i < e; i++) {
                    if (cu[i + 4] != oc[i + 4]) {
                        if (x0 == 0xFF) x0 = i;
                        x1 = i + 1;
                        row[i] = cu[i + 4];
                    }
                }
                tx = e;
            }
            if (!inv && x1) { row_changed[y] = 1; s.span[y][0] = (uint8_t)x0; s.span[y][1] = (uint8_t)x1; }
            /* rotate: N1 <- CU (new row y), OM <- OC <- ON <- old row y+2 */
            t = n1; n1 = cu; cu = t;
            t = om; om = oc; oc = on; on = t;
            ld_row(on, fb, (int)y + 2);
        }
    }
    return s.ok;
}
