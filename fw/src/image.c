#include "image.h"
#include "nors.h"

/* Nibble-table CRC-32: 64 B of table, two lookups per byte (~1.9 MB image in well under a second). */
static const uint32_t k_crc32_nib[16] = {
    0x00000000UL, 0x1DB71064UL, 0x3B6E20C8UL, 0x26D930ACUL, 0x76DC4190UL, 0x6B6B51F4UL, 0x4DB26158UL, 0x5005713CUL,
    0xEDB88320UL, 0xF00F9344UL, 0xD6D6A3E8UL, 0xCB61B38CUL, 0x9B64C2B0UL, 0x86D3D2D4UL, 0xA00AE278UL, 0xBDBDF21CUL,
};

uint32_t crc32_update(uint32_t crc, const uint8_t *p, uint32_t n) {
    while (n-- != 0U) {
        crc ^= *p++;
        crc = (crc >> 4) ^ k_crc32_nib[crc & 15U];
        crc = (crc >> 4) ^ k_crc32_nib[crc & 15U];
    }
    return crc;
}

uint16_t crc16_step(uint16_t crc, uint8_t b) {
    crc ^= (uint16_t)((uint16_t)b << 8);
    for (uint32_t i = 0; i < 8U; i++) {
        crc = (crc & 0x8000U) ? (uint16_t)((crc << 1) ^ 0x1021U) : (uint16_t)(crc << 1);
    }
    return crc;
}

/* A section [off, off+len) must lie after the header and inside total_len (no overflow). */
static bool sect_ok(uint32_t off, uint32_t len, uint32_t total) {
    return off >= IMG_HDR_SIZE && off <= total && len <= total - off;
}

static bool hdr_ok(const uint8_t *h, uint32_t version) {
    return rd_le32(h) == IMG_MAGIC && rd_le16(h + 4) == version && rd_le16(h + 6) == IMG_HDR_SIZE &&
           (crc32_update(0xFFFFFFFFUL, h, 60U) ^ 0xFFFFFFFFUL) == rd_le32(h + 60);
}

bool img_is_old(void) {
    uint8_t h[IMG_HDR_SIZE];
    nor_read(NOR_VID_BASE, h, IMG_HDR_SIZE);
    return hdr_ok(h, 1U) || hdr_ok(h, 2U);
}

bool img_parse_header(const uint8_t *h, img_info_t *o) {
    if (!hdr_ok(h, IMG_VERSION)) return false;
    o->w = rd_le16(h + 8);
    o->h = rd_le16(h + 10);
    o->fps_num = rd_le16(h + 12);
    o->fps_den = rd_le16(h + 14);
    o->frame_count = rd_le32(h + 16);
    o->video_off = rd_le32(h + 20);
    o->video_len = rd_le32(h + 24);
    o->audio_off = rd_le32(h + 28);
    o->audio_len = rd_le32(h + 32);
    o->total_len = rd_le32(h + 36);
    o->payload_crc = rd_le32(h + 40);
    o->led_off = rd_le32(h + 44);
    o->led_len = rd_le32(h + 48);
    if (o->w == 0U || o->w > 160U || (o->w & 7U) != 0U || o->h == 0U || o->h > 128U) return false;
    if (o->fps_num == 0U || o->fps_den == 0U) return false;
    /* frame period >= 1 ms and <= 10 s */
    if ((uint32_t)o->fps_den * 1000UL < o->fps_num || o->fps_den > 10U * (uint32_t)o->fps_num) return false;
    if (o->total_len < IMG_HDR_SIZE || o->total_len > NOR_VID_MAX) return false;
    if (!sect_ok(o->video_off, o->video_len, o->total_len)) return false;
    if (!sect_ok(o->audio_off, o->audio_len, o->total_len) || o->audio_len < BATS_HDR_SIZE) return false;
    if (o->led_len != 0U && (!sect_ok(o->led_off, o->led_len, o->total_len) || (o->led_len & 3U) != 0U)) return false;
    uint8_t a[BATS_HDR_SIZE];
    nor_read(NOR_VID_BASE + o->audio_off, a, BATS_HDR_SIZE);
    if (rd_le32(a) != BATS_MAGIC || rd_le16(a + 4) != BATS_TICK_HZ) return false;
    o->bats_flags = rd_le16(a + 6);
    if ((o->bats_flags & ~BATS_INTERP) != 0U) return false;
    o->bats_ticks = rd_le32(a + 8);
    uint32_t len = rd_le32(a + 12);
    return len <= o->audio_len - BATS_HDR_SIZE && o->bats_ticks <= NOR_VID_MAX && len == (o->bats_ticks + 1U) / 2U * 5U;
}
