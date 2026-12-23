/* Host test driver for fw/src/vdec.c.
 * usage: host_dec <badapple.img> <out.bin>
 * Maps the image at NOR 0x010000 (as on the radio), decodes every frame with vdec_next() and writes per frame:
 * fb (h * w/8 bytes) + row_changed (h bytes) + spans (2*h bytes, x0/x1, only meaningful where row_changed). */
#include <stdio.h>
#include <stdlib.h>
#include "nors.h"
#include "../../fw/src/vdec.h"

const uint8_t *stub_nor;
uint32_t stub_base = 0x010000, stub_len, stub_reads;
static uint32_t pos;
void nors_open(uint32_t addr) { pos = addr; }
uint8_t nors_byte(void) {
    uint32_t a = pos++;
    stub_reads++;
    if (a < stub_base || a - stub_base >= stub_len) return 0xFF;
    return stub_nor[a - stub_base];
}

static uint32_t le(const uint8_t *p, int n) { uint32_t v = 0; while (n--) v = (v << 8) | p[n]; return v; }

int main(int argc, char **argv) {
    if (argc < 3) { fprintf(stderr, "usage: host_dec img out\n"); return 2; }
    FILE *f = fopen(argv[1], "rb");
    if (!f) return 2;
    static uint8_t img[4 << 20];
    stub_len = (uint32_t)fread(img, 1, sizeof img, f);
    fclose(f);
    stub_nor = img;
    if (le(img, 4) != 0x4C504142u) { fprintf(stderr, "bad magic\n"); return 1; }
    unsigned w = le(img + 8, 2), h = le(img + 10, 2), nfr = le(img + 16, 4);
    uint32_t voff = le(img + 20, 4), vlen = le(img + 24, 4);
    static uint8_t fb[128 * 20], rc[128];
    FILE *o = fopen(argv[2], "wb");
    vdec_init(stub_base + voff, vlen, (uint16_t)w, (uint16_t)h);
    unsigned n = 0;
    while (vdec_next(fb, rc)) {
        fwrite(fb, 1, h * (w / 8), o);
        fwrite(rc, 1, h, o);
        for (unsigned y = 0; y < h; y++) { uint8_t sp[2]; vdec_row_span((uint16_t)y, &sp[0], &sp[1]); fwrite(sp, 1, 2, o); }
        n++;
    }
    fclose(o);
    printf("decoded %u frames (header says %u), %u NOR bytes read of %u\n", n, nfr, stub_reads, vlen);
    return n == nfr ? 0 : 1;
}
