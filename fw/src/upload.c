#include "app.h"
#include "hal.h"
#include "lcd.h"
#include "nors.h"
#include "image.h"

/* Upload mode (SPEC "Upload protocol").
 * PC -> radio frames: 0xA5 0x5A | cmd u8 | len u16 LE | payload | crc16 CCITT-FALSE (LE) over cmd..payload.
 * Radio -> PC: one byte, 0x06 ACK / 0x15 NAK (bad CRC, bad state: PC retries) / 0x18 fatal; HELLO adds the
 * line "BAPL1 <max_bytes>\n" after its ACK. The radio never echoes and ignores bytes until 0xA5 0x5A.
 *
 * Power-cut safety: the 64-byte header of DATA offset 0 is NOT written with its frame (those bytes stay
 * erased = invalid magic). It is kept in RAM and programmed only by END, after the whole image has been read
 * back from NOR and its header and payload CRC-32 match. An interrupted upload therefore always boots
 * into upload mode instead of playing a half-written video. */

#define CMD_HELLO 0x01U
#define CMD_BEGIN 0x02U
#define CMD_DATA  0x03U
#define CMD_END   0x04U
#define R_ACK     0x06
#define R_NAK     0x15
#define R_FATAL   0x18
#define MAX_PAY   (4U + 4096U)
#define GAP_MS    300UL      /* inter-byte gap that abandons a partial frame */

enum { P_SYNC0, P_SYNC1, P_CMD, P_LEN0, P_LEN1, P_PAY, P_CRC0, P_CRC1 };

static struct {
    uint8_t  *pay;          /* frame payload (MAX_PAY) followed by the held-back header (64) */
    uint8_t  *hdr;
    uint32_t total;         /* BEGIN total_len, 0 = no transfer open */
    uint32_t expected;      /* next offset */
    uint32_t erased_from, erased_to; /* range blank from the last 64 KB block erase */
    uint32_t last_byte_ms;
    uint16_t len, n, crc, rx_crc;
    uint8_t  st, cmd;
    bool     can_exit;
    bool     done;          /* END verified and committed */
    uint32_t bar_px;        /* progress bar pixels already filled */
} s_up;

/* ------------------------------------------------------------------ screen */
#define BAR_X 10
#define BAR_Y 64
#define BAR_W 140
#define BAR_H 10

static void line(int y, const char *s, uint16_t fg) {
    lcd_fill_rect(0, y, LCD_W, 8, COL_BLACK);
    lcd_str_center(y, s, fg, COL_BLACK, 1U);
}

static void ui_title(const char *s, uint16_t fg) { line(22, s, fg); }
static void ui_status(const char *s, uint16_t fg) { line(96, s, fg); }

static void ui_bar_reset(void) {
    lcd_fill_rect(BAR_X - 1, BAR_Y - 1, BAR_W + 2, 1, COL_GRAY);
    lcd_fill_rect(BAR_X - 1, BAR_Y + BAR_H, BAR_W + 2, 1, COL_GRAY);
    lcd_fill_rect(BAR_X - 1, BAR_Y, 1, BAR_H, COL_GRAY);
    lcd_fill_rect(BAR_X + BAR_W, BAR_Y, 1, BAR_H, COL_GRAY);
    lcd_fill_rect(BAR_X, BAR_Y, BAR_W, BAR_H, COL_DARK);
    s_up.bar_px = 0U;
}

/* Incremental: only the newly filled part of the bar is drawn. */
static void ui_progress(uint32_t done, uint32_t total, uint16_t col) {
    uint32_t px = (total == 0U) ? 0U : (done * BAR_W) / total  /* done <= 1,966,080: no overflow */;
    if (px > BAR_W) px = BAR_W;
    if (px > s_up.bar_px) {
        lcd_fill_rect(BAR_X + (int)s_up.bar_px, BAR_Y, (int)(px - s_up.bar_px), BAR_H, col);
        s_up.bar_px = px;
    }
    char t[28];
    ui_u32(t, done);
    char *p = t;
    while (*p) p++;
    *p++ = ' '; *p++ = '/'; *p++ = ' ';
    ui_u32(p, total);
    while (*p) p++;
    *p++ = ' '; *p++ = 'B'; *p = '\0';
    line(80, t, COL_WHITE);
}

static void ui_screen(void) {
    lcd_clear(COL_BLACK);
    lcd_str_center(4, "BAD APPLE PLAYER " BA_VERSION_STR, COL_GRAY, COL_BLACK, 1U);
    ui_title("WAITING FOR VIDEO", COL_WHITE);
    lcd_str_center(36, "RUN UPLOAD.PY ON THE PC", COL_AMBER, COL_BLACK, 1U);
    lcd_str_center(46, "K1 CABLE  115200 BAUD", COL_GRAY, COL_BLACK, 1U);
    ui_bar_reset();
    ui_status("READY", COL_GRAY);
    line(116, s_up.can_exit ? "EXIT: PLAY VIDEO" : img_is_old() ? "OLD VIDEO: SEND V2.1 FILE" : "NO VIDEO IN MEMORY",
         COL_GRAY);
}

/* ------------------------------------------------------------------ protocol */
static void reply(uint8_t r) { hal_uart_putc((char)r); }

static void fatal(const char *msg) {
    s_up.total = 0U;
    ui_title("UPLOAD FAILED", COL_RED);
    ui_status(msg, COL_RED);
    reply(R_FATAL);
}

/* Erase (if needed), program, verify one DATA chunk; one full retry with a 4 KB erase. */
static bool write_chunk(uint32_t off, const uint8_t *d, uint32_t n, bool fresh) {
    uint32_t a = NOR_VID_BASE + off;
    uint32_t skip = (off == 0U) ? IMG_HDR_SIZE : 0U;   /* header held back until END */
    for (uint32_t attempt = 0; attempt < 2U; attempt++) {
        bool ok;
        if (attempt == 0U && fresh && (a & 0xFFFFUL) == 0UL && (s_up.total - off) >= 0x10000UL) {
            ok = nor_erase_64k(a);
            s_up.erased_from = a;
            s_up.erased_to = ok ? a + 0x10000UL : a;
        } else if (attempt == 0U && fresh && a >= s_up.erased_from && a + 0x1000UL <= s_up.erased_to) {
            ok = true;                                   /* still blank from the block erase */
        } else {
            ok = nor_erase_4k(a);
        }
        power_check();
        ok = ok && nor_program(a + skip, d + skip, n - skip);
        ok = ok && nor_verify(a + skip, d + skip, n - skip);
        if (ok) return true;
    }
    return false;
}

static void do_data(void) {
    if (s_up.total == 0U || s_up.len < 5U) { reply(R_NAK); return; }
    uint32_t off = rd_le32(s_up.pay);
    uint32_t n = (uint32_t)s_up.len - 4U;
    bool fresh = (off == s_up.expected);
    if (!fresh && !(off + 0x1000UL == s_up.expected)) { fatal("ERR: WRONG OFFSET"); return; }
    if ((off & 0xFFFUL) != 0UL || n > 4096U || off >= s_up.total || n > s_up.total - off ||
        (n != 4096U && off + n != s_up.total) || (off == 0U && n < IMG_HDR_SIZE)) {
        fatal("ERR: BAD DATA FRAME");
        return;
    }
    if (off == 0U) {
        for (uint32_t i = 0; i < IMG_HDR_SIZE; i++) s_up.hdr[i] = s_up.pay[4U + i];
        s_up.can_exit = false;                           /* the old video is being overwritten */
    }
    if (!write_chunk(off, s_up.pay + 4, n, fresh)) { fatal("ERR: NOR WRITE/VERIFY"); return; }
    if (fresh) s_up.expected = off + n;
    ui_progress(s_up.expected, s_up.total, COL_GREEN);
    reply(R_ACK);
}

static void do_end(void) {
    if (s_up.total == 0U) { reply(R_NAK); return; }
    if (s_up.expected != s_up.total) { fatal("ERR: DATA MISSING"); return; }
    img_info_t inf;
    if (!img_parse_header(s_up.hdr, &inf) || inf.total_len != s_up.total) { fatal("ERR: BAD HEADER"); return; }
    ui_title("VERIFYING", COL_AMBER);
    ui_bar_reset();
    uint32_t crc = 0xFFFFFFFFUL;
    uint8_t *tmp = s_up.pay;                             /* payload buffer is free now */
    for (uint32_t o = IMG_HDR_SIZE; o < s_up.total;) {
        uint32_t k = s_up.total - o;
        if (k > 4096U) k = 4096U;
        nor_read(NOR_VID_BASE + o, tmp, k);
        crc = crc32_update(crc, tmp, k);
        o += k;
        if ((o & 0xFFFFUL) < 4096U || o == s_up.total) {
            ui_progress(o, s_up.total, COL_AMBER);
            power_check();
        }
    }
    if ((crc ^ 0xFFFFFFFFUL) != inf.payload_crc) { fatal("ERR: IMAGE CRC MISMATCH"); return; }
    /* Commit point: the header makes the image valid. Its 64 bytes are still erased (never programmed). */
    if (!nor_program(NOR_VID_BASE, s_up.hdr, IMG_HDR_SIZE) || !nor_verify(NOR_VID_BASE, s_up.hdr, IMG_HDR_SIZE)) {
        fatal("ERR: HEADER WRITE");
        return;
    }
    ui_title("UPLOAD COMPLETE", COL_GREEN);
    ui_status("IMAGE OK - STARTING", COL_GREEN);
    s_up.done = true;
    reply(R_ACK);
}

static void do_frame(void) {
    switch (s_up.cmd) {
    case CMD_HELLO: {
        reply(R_ACK);
        char t[24] = "BAPL1 ";
        ui_u32(t + 6, NOR_VID_MAX);
        hal_uart_puts(t);
        hal_uart_putc('\n');
        ui_status("PC CONNECTED", COL_WHITE);
        break;
    }
    case CMD_BEGIN: {
        if (s_up.len != 4U) { reply(R_NAK); break; }
        uint32_t t = rd_le32(s_up.pay);
        if (t < IMG_HDR_SIZE || t > NOR_VID_MAX) { fatal("ERR: IMAGE TOO BIG"); break; }
        s_up.total = t;
        s_up.expected = 0U;
        s_up.erased_from = s_up.erased_to = 0U;
        ui_title("RECEIVING VIDEO", COL_WHITE);
        ui_bar_reset();
        ui_progress(0U, t, COL_GREEN);
        ui_status("", COL_GRAY);
        reply(R_ACK);
        break;
    }
    case CMD_DATA: do_data(); break;
    case CMD_END:  do_end();  break;
    default:       reply(R_NAK); break;
    }
}

/* Returns true when a frame ended with END + ACK (image committed). */
static bool rx_byte(uint8_t b) {
    switch (s_up.st) {
    case P_SYNC0: if (b == 0xA5U) s_up.st = P_SYNC1; return false;
    case P_SYNC1: s_up.st = (b == 0x5AU) ? P_CMD : ((b == 0xA5U) ? P_SYNC1 : P_SYNC0); return false;
    case P_CMD:   s_up.cmd = b; s_up.crc = crc16_step(0xFFFFU, b); s_up.st = P_LEN0; return false;
    case P_LEN0:  s_up.len = b; s_up.crc = crc16_step(s_up.crc, b); s_up.st = P_LEN1; return false;
    case P_LEN1:
        s_up.len = (uint16_t)(s_up.len | ((uint16_t)b << 8));
        s_up.crc = crc16_step(s_up.crc, b);
        s_up.n = 0U;
        if (s_up.len > MAX_PAY) { s_up.st = P_SYNC0; reply(R_NAK); return false; }
        s_up.st = (s_up.len == 0U) ? P_CRC0 : P_PAY;
        return false;
    case P_PAY:
        s_up.pay[s_up.n++] = b;
        s_up.crc = crc16_step(s_up.crc, b);
        if (s_up.n == s_up.len) s_up.st = P_CRC0;
        return false;
    case P_CRC0:  s_up.rx_crc = b; s_up.st = P_CRC1; return false;
    default:
        s_up.rx_crc = (uint16_t)(s_up.rx_crc | ((uint16_t)b << 8));
        s_up.st = P_SYNC0;
        if (s_up.rx_crc != s_up.crc) { reply(R_NAK); return false; }
        do_frame();
        return s_up.done;
    }
}

bool upload_run(uint8_t *buf, bool can_exit) {
    s_up.pay = buf;
    s_up.hdr = buf + MAX_PAY;
    s_up.total = 0U;
    s_up.st = P_SYNC0;
    s_up.can_exit = can_exit;
    s_up.done = false;
    ui_screen();
    hal_keypad_flush();
    { uint8_t d; while (hal_uart_getc(&d)) {} }          /* drop stale bytes */
    for (;;) {
        power_check();
        hal_keypad_poll();
        if (hal_keypad_pop() == KEY_EXIT && s_up.can_exit) return false;
        uint8_t b;
        bool got = false;
        while (hal_uart_getc(&b)) {
            got = true;
            if (rx_byte(b)) {
                hal_delay_ms(800U);                      /* let the PC read the ACK; show the result */
                return true;
            }
        }
        uint32_t now = hal_millis();
        if (got) {
            s_up.last_byte_ms = now;
        } else if (s_up.st != P_SYNC0 && (now - s_up.last_byte_ms) > GAP_MS) {
            s_up.st = P_SYNC0;                           /* stalled partial frame: resync silently */
        }
    }
}
