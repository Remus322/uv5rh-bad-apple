#ifndef IMAGE_H
#define IMAGE_H

#include <stdint.h>
#include <stdbool.h>

/* Video image header (SPEC "NOR image layout"), 64 B little-endian at NOR_VID_BASE. */
#define IMG_MAGIC     0x4C504142UL   /* "BAPL" */
#define IMG_VERSION   3U             /* 3 = BATS3 audio + LED track; 1, 2 = firmware v1.x, v2.0 */
#define IMG_HDR_SIZE  64U
#define BATS_MAGIC    0x33544142UL   /* "BAT3": audio section header, 16 B, then the packed ticks */
#define BATS_HDR_SIZE 16U
#define BATS_TICK_HZ  2000U
#define BATS_INTERP   1U             /* header flag: interpolate the gain at 4 kHz (audio.c) */

typedef struct {
    uint16_t w, h;
    uint16_t fps_num, fps_den;
    uint32_t frame_count;
    uint32_t video_off, video_len;
    uint32_t audio_off, audio_len;
    uint32_t total_len;
    uint32_t payload_crc;
    uint32_t bats_ticks;     /* packed ticks (5 bytes per 2), starting at audio_off + BATS_HDR_SIZE */
    uint16_t bats_flags;     /* BATS_INTERP */
    uint32_t led_off, led_len;   /* LED events, 4 bytes each; led_len 0 = none */
} img_info_t;

/* CRC-32 (reflected, poly 0xEDB88320, init/xorout 0xFFFFFFFF), incremental: crc = crc32_update(0xFFFFFFFF, ..)
 * ... final ^ 0xFFFFFFFF. */
uint32_t crc32_update(uint32_t crc, const uint8_t *p, uint32_t n);
/* CRC-16/CCITT-FALSE step (poly 0x1021, init 0xFFFF, no reflection, no xorout) */
uint16_t crc16_step(uint16_t crc, uint8_t b);

/* Structural + header-CRC check of a 64-byte header (no payload CRC), then the BATS3 header of its audio section,
 * which is read from NOR (upload.c calls this after the payload has been written). Fills *out when valid. */
bool img_parse_header(const uint8_t *hdr, img_info_t *out);
/* The NOR holds an image made for an older firmware (valid header, version 1 or 2). */
bool img_is_old(void);

static inline uint32_t rd_le32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}
static inline uint16_t rd_le16(const uint8_t *p) {
    return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

#endif /* IMAGE_H */
