/* Bad Apple!! player firmware for the Baofeng UV-5RH (BK4819 board). See docs/SPEC.md.
 *
 * Boot: hal_init, lcd_init (black, backlight on), BK4819 init (all blocks off, AF muted, PA off: this firmware
 * never transmits), then the 64-byte image header at NOR 0x010000 is checked (structure + header CRC only;
 * the payload CRC is checked once, by the upload END command, before the header is ever written, so a valid
 * header means a verified image and boot stays fast). Invalid header or MENU held at power-on -> upload mode.
 * Playback: title card, then frame k is shown at t0 + k * fps_den / fps_num (hal_millis()); a late frame is
 * decoded but not drawn (the next draw catches up). The music is a stream of tone generator states at 2000 per second,
 * played with the LED track by the 4 kHz timer interrupt from the same clock (audio.c); the main loop only keeps its
 * RAM buffer filled. End: the last frame holds 2 s, then the video loops. EXIT restarts. The power knob works
 * everywhere (power_check()). */
#include <stddef.h>
#include "app.h"
#include "hal.h"
#include "lcd.h"
#include "bk4819.h"
#include "nors.h"
#include "image.h"
#include "audio.h"
#include "vdec.h"

#define FB_MAX   (160U / 8U * 128U)
#define HOLD_MS  2000UL
#define TITLE_MS 2500UL

/* Playback buffers and the upload buffer are never used at the same time. */
static union {
    struct {
        uint8_t fb[FB_MAX];      /* decoder frame (decoder state, updated in place) */
        uint8_t shown[FB_MAX];   /* what the panel shows now: spans are computed against it */
        uint8_t row_changed[128];
    } p;
    uint8_t up[UPLOAD_BUF_SIZE];
} s_buf;

static struct {
    img_info_t inf;
    uint32_t   t0;          /* hal_millis() when frame 0 was shown */
    uint16_t   stride;      /* bytes per row */
    uint16_t   x0, y0;      /* letterbox offset */
    uint16_t   resume_row;  /* where an interrupted draw continues */
} s_pl;

/* ------------------------------------------------------------------ power */
static void power_down(void) __attribute__((noreturn));
static void power_down(void) {
    audio_stop();            /* music ramped to idle, LEDs off, the interrupt off the BK4819 bus */
    bk_snd_close();          /* PB7 off, tone registers torn down */
    hal_set_speaker(false);
    bk4819_sleep();          /* PA off, RF switches off, BK4819 powered down */
    lcd_clear(COL_BLACK);
    hal_power_off();
}

void power_check(void) {
    static uint32_t off_since;
    if (!hal_power_key_pressed()) {
        off_since = 0U;
        return;
    }
    uint32_t now = hal_millis();
    if (off_since == 0U) {
        off_since = now | 1U;
    } else if ((int32_t)(now - off_since) >= 50) {   /* knob OFF for 50 ms (contact bounce filter); signed: the | 1
                                                      * above can be 1 ms ahead */
        power_down();
    }
}

void ui_u32(char *out, uint32_t v) {
    char t[10];
    int n = 0;
    do { t[n++] = (char)('0' + v % 10U); v /= 10U; } while (v != 0U);
    while (n > 0) *out++ = t[--n];
    *out = '\0';
}

/* nors.c calls this after each 256-byte refill: keeps the music buffer filled while vdec decodes. */
void nors_refill_hook(void) { audio_service(); }

/* ------------------------------------------------------------------ display */
/* Sends fb bytes [b0, b1] of row r as one 1-row LCD window (1 bit -> RGB565 0x0000 / 0xFFFF). */
static void blit_span(uint32_t r, uint32_t b0, uint32_t b1) {
    const uint8_t *s = &s_buf.p.fb[r * s_pl.stride];
    uint16_t x = (uint16_t)(s_pl.x0 + b0 * 8U);
    uint16_t y = (uint16_t)(s_pl.y0 + r);
    lcd_begin_pixels(x, y, (uint16_t)(x + (b1 - b0 + 1U) * 8U - 1U), y);
    for (uint32_t i = b0; i <= b1; i++) {
        uint32_t v = s[i];
        for (uint32_t m = 0x80U; m != 0U; m >>= 1) {
            uint8_t c = (v & m) ? 0xFFU : 0x00U;
            hal_spi2_put8(c);
            hal_spi2_put8(c);
        }
        s_buf.p.shown[r * s_pl.stride + i] = (uint8_t)v;
    }
    lcd_end_pixels();
}

/* Rewrites the changed spans of one row. Runs of differing bytes separated by fewer than 2 equal bytes are
 * merged (resending one equal byte = 16 SPI bytes ~ the cost of a new window). Returns true if it drew. */
static bool draw_row(uint32_t r) {
    const uint8_t *f = &s_buf.p.fb[r * s_pl.stride];
    const uint8_t *s = &s_buf.p.shown[r * s_pl.stride];
    uint32_t n = s_pl.stride, i = 0U;
    bool drew = false;
    while (i < n) {
        if (f[i] == s[i]) { i++; continue; }
        uint32_t b0 = i, b1 = i, eq = 0U;
        for (i++; i < n; i++) {
            if (f[i] != s[i]) { b1 = i; eq = 0U; }
            else if (++eq >= 2U) break;
        }
        blit_span(r, b0, b1);
        audio_service();
        drew = true;
    }
    return drew;
}

/* Draws every row that differs from the panel, starting where the last draw stopped. Stops (keeping the
 * rest for the next frame) when the deadline (ms since t0) passes; deadline_ms = UINT32_MAX: no limit. */
static void draw_frame(uint32_t deadline_ms, bool limited) {
    uint32_t h = s_pl.inf.h;
    uint32_t r = s_pl.resume_row;
    for (uint32_t k = 0; k < h; k++) {
        bool drew = draw_row(r);
        if (++r >= h) r = 0U;
        /* deadline checked only after rows that drew (unchanged rows cost ~1 us) */
        if (drew && limited && (int32_t)((hal_millis() - s_pl.t0) - deadline_ms) >= 0) break;
    }
    s_pl.resume_row = (uint16_t)r;
}

/* ------------------------------------------------------------------ sound diagnostic (BA_SOUND_DIAG builds) */
#ifndef BA_SOUND_DIAG
#define BA_SOUND_DIAG 0
#endif
#if BA_SOUND_DIAG
static void diag_label(const char *a, const char *b) {
    lcd_clear(COL_BLACK);
    lcd_str_center(40, a, COL_WHITE, COL_BLACK, 2U);
    lcd_str_center(70, b, COL_GRAY, COL_BLACK, 1U);
}

/* One local beep with the exact register sequence of the CYBER v4.6 boot chime (hardware-verified on this
 * radio), parametrised by route (REG_47), AF gain (REG_48) and Tone1 gain (REG_70 bits 14:8). */
static void diag_beep(uint16_t word, uint8_t gain, uint16_t r47, uint16_t r48, uint32_t ms) {
    bk4819_write(0x71, 0x0000);
    bk4819_write(0x70, 0x8000);
    bk4819_write(0x30, 0x0000);
    bk4819_write(0x30, 0x0302);
    bk4819_write(0x47, r47);
    bk4819_write(0x48, r48);
    bk4819_write(0x71, 0x0000);
    hal_delay_ms(16U);
    hal_set_speaker(true);
    hal_delay_ms(12U);
    bk4819_write(0x71, word);
    for (uint32_t g = 16U; ; g += 16U) {
        if (g > gain) g = gain;
        bk4819_write(0x70, (uint16_t)(0x8000U | (g << 8)));
        hal_delay_us(785U);
        if (g == gain) break;
    }
    hal_delay_ms(ms);
    bk4819_write(0x70, 0x8000);
    hal_delay_ms(2U);
    hal_set_speaker(false);
    hal_delay_ms(22U);
    bk4819_write(0x71, 0x0000);
    bk4819_write(0x70, 0x0000);
    bk4819_write(0x30, 0x0000);
    bk4819_write(0x30, 0xBFF1);               /* back to RX idle, as CYBER's tone_session_stop() */
    bk4819_write(0x47, 0x6040);
    bk4819_write(0x48, 0xB3BF);
    hal_delay_ms(600U);
}

static void diag_hex(char *o, const char *lbl, uint16_t v) {
    while (*lbl) *o++ = *lbl++;
    for (int s = 12; s >= 0; s -= 4) *o++ = "0123456789ABCDEF"[(v >> s) & 0xFU];
    *o = '\0';
}

/* Page 0: can we talk to the BK4819 at all? Reads the chip ID (0x4819 expected, CYBER shows it on its splash)
 * and the registers bk4819_init()/bk_rx_idle() wrote: any mismatch = the bus does not work in this build. */
static void diag_regs(void) {
    static const uint8_t  k_reg[] = { 0x00, 0x37, 0x30, 0x47, 0x48, 0x33, 0x36, 0x7D };
    static const uint16_t k_exp[] = { 0x4819, 0x1F0F, 0xBFF1, 0x6040, 0xB3BF, 0x0020, 0x007F, 0xE952 };
    char t[24];
    lcd_clear(COL_BLACK);
    lcd_str_center(4, "BK4819 READBACK", COL_WHITE, COL_BLACK, 1U);
    uint32_t bad = 0U;
    for (uint32_t i = 0; i < sizeof(k_reg); i++) {
        uint16_t v = bk4819_read(k_reg[i]);
        if (k_reg[i] == 0x33) v &= 0x00FFU;          /* low byte = GPIO outputs we drive */
        bool ok = (v == k_exp[i]);
        if (!ok) bad++;
        char lbl[8] = "REG 00 ";
        lbl[4] = "0123456789ABCDEF"[k_reg[i] >> 4];
        lbl[5] = "0123456789ABCDEF"[k_reg[i] & 15U];
        diag_hex(t, lbl, v);
        lcd_str_scale(16, 18 + (int)i * 11, t, ok ? COL_WHITE : COL_GRAY, COL_BLACK, 1U);
        lcd_str_scale(112, 18 + (int)i * 11, ok ? "OK" : "BAD", ok ? COL_WHITE : COL_GRAY, COL_BLACK, 1U);
    }
    lcd_str_center(112, bad ? "BUS PROBLEM" : "BUS OK", COL_WHITE, COL_BLACK, 1U);
    hal_delay_ms(6000U);
}

static void sound_diag(void) {
    diag_regs();
    diag_label("TEST 1", "CYBER BOOT BEEP 660 HZ");
    diag_beep(0x1A9EU, 96U, 0x6240U, 0xB3BFU, 500U);          /* = CYBER boot chime note */
    diag_label("TEST 2", "1 KHZ, MAX GAIN");
    diag_beep(0x2854U, 127U, 0x6240U, 0xB3BFU, 700U);
    diag_label("TEST 3", "STOCK BEEP ROUTE");
    diag_beep(0x2854U, 60U, 0x6340U, 0xB8A2U, 700U);          /* stock 5RH: REG_47 0x6340, REG_48 0xB8A2, 0xBC00 */
    diag_label("TEST 4", "RADIO NOISE (HISS)");
    bk4819_write(0x30, 0x0000);                               /* RX on 146.52 MHz, squelch ignored: AF on */
    bk4819_write(0x30, 0x0200);
    bk4819_write(0x30, 0xBFF1);
    bk4819_write(0x47, 0x6140);                               /* FM demod -> AF (CYBER open-squelch value) */
    bk4819_write(0x48, 0xB3BF);
    hal_delay_ms(30U);
    hal_set_speaker(true);
    hal_delay_ms(2000U);
    hal_set_speaker(false);
    bk4819_write(0x47, 0x6040);
    hal_delay_ms(400U);
    diag_label("TEST 5", "VIDEO SOUND ENGINE");
}
#endif

/* ------------------------------------------------------------------ screens */
static void title_card(void) {
#if BA_SOUND_DIAG
    sound_diag();
#endif
    char t[32];
    const img_info_t *in = &s_pl.inf;
    lcd_clear(COL_BLACK);
    lcd_str_scale(LCD_W - 26, 2, BA_VERSION_STR, COL_GRAY, COL_BLACK, 1U);
    lcd_str_center(30, "BAD APPLE!!", COL_WHITE, COL_BLACK, 2U);
    lcd_str_center(52, "TOUHOU PROJECT", COL_GRAY, COL_BLACK, 1U);
    lcd_str_center(62, "SHADOW ART PV", COL_GRAY, COL_BLACK, 1U);
    char *p = t;
    ui_u32(p, in->w); while (*p) p++;
    *p++ = 'X';
    ui_u32(p, in->h); while (*p) p++;
    *p++ = ' '; *p++ = ' ';
    ui_u32(p, ((uint32_t)in->fps_num + in->fps_den / 2U) / in->fps_den); while (*p) p++;
    *p++ = ' '; *p++ = 'F'; *p++ = 'P'; *p++ = 'S'; *p = '\0';
    lcd_str_center(86, t, COL_DARK, COL_BLACK, 1U);
    lcd_str_center(112, "EXIT: RESTART", COL_DARK, COL_BLACK, 1U);
    bk_snd_open();                         /* pop-free speaker start while the card is shown */
    hal_keypad_flush();
    uint32_t t0 = hal_millis();
    while ((hal_millis() - t0) < TITLE_MS) {
        power_check();
        hal_keypad_poll();
        if (hal_keypad_pop() != KEY_NONE) break;
    }
}

/* Plays the video once, until its end or EXIT. Returns false when not even its first frame can be decoded. */
static bool play_once(void) {
    const img_info_t *in = &s_pl.inf;
    uint32_t fsz = (uint32_t)s_pl.stride * in->h;
    for (uint32_t i = 0; i < fsz; i++) { s_buf.p.fb[i] = 0U; s_buf.p.shown[i] = 0U; }
    lcd_clear(COL_BLACK);
    hal_keypad_flush();
    vdec_init(NOR_VID_BASE + in->video_off, in->video_len, in->w, in->h);
    const audio_src_t src = { NOR_VID_BASE + in->audio_off + BATS_HDR_SIZE, in->bats_ticks,
                              NOR_VID_BASE + in->led_off, in->led_len, (in->bats_flags & BATS_INTERP) != 0U };
    audio_open(&src);
    s_pl.resume_row = 0U;

    const uint32_t per_num = (uint32_t)in->fps_den * 1000UL; /* frame period = per_num / fps_num ms */
    uint32_t t_frame = 0U, rem = 0U;      /* ms since t0 at which the current frame is due */
    bool first = true;
    for (;;) {
        if (!vdec_next(s_buf.p.fb, s_buf.p.row_changed)) {
            if (!first) break;
            audio_stop();
            return false;
        }
        if (first) {
            s_pl.t0 = hal_millis() + 2U;  /* just ahead, so the interrupt sees tick 0 itself */
            audio_start(s_pl.t0);
            first = false;
        }
        rem += per_num;
        uint32_t t_next = t_frame + rem / in->fps_num;
        rem %= in->fps_num;
        /* wait until this frame is due */
        audio_service();                  /* also when this frame is late and nothing below runs */
        while ((int32_t)((hal_millis() - s_pl.t0) - t_frame) < 0) {
            audio_service();
            power_check();
            hal_keypad_poll();
        }
        if ((int32_t)((hal_millis() - s_pl.t0) - t_next) < 0) {
            draw_frame(t_next, true);     /* late frames are skipped; partial draws resume next frame */
        }
        t_frame = t_next;
        power_check();
        hal_keypad_poll();
        if (hal_keypad_pop() == KEY_EXIT) {
            audio_stop();
            return true;
        }
    }
    /* End of the video: finish the picture, let the music play on, hold, then loop. */
    draw_frame(0U, false);
    uint32_t end = t_frame + HOLD_MS;
    while ((int32_t)((hal_millis() - s_pl.t0) - end) < 0) {
        audio_service();
        power_check();
        hal_keypad_poll();
        if (hal_keypad_pop() == KEY_EXIT) break;
    }
    audio_stop();
    return true;
}

static bool load_header(void) {
    uint8_t h[IMG_HDR_SIZE];
    nor_read(NOR_VID_BASE, h, IMG_HDR_SIZE);
    if (!img_parse_header(h, &s_pl.inf)) return false;
    s_pl.stride = (uint16_t)(s_pl.inf.w / 8U);
    s_pl.x0 = (uint16_t)((LCD_W - s_pl.inf.w) / 2U);
    s_pl.y0 = (uint16_t)((LCD_H - s_pl.inf.h) / 2U);
    return true;
}

static bool menu_held(void) {
    if (hal_keypad_raw() != KEY_MENU) return false;
    hal_delay_ms(20U);
    return hal_keypad_raw() == KEY_MENU;
}

int main(void) {
    hal_init();
    lcd_init();
    bk4819_init();

    bool valid = load_header();
    bool force_upload = menu_held();
    for (;;) {
        while (!valid || force_upload) {
            bool ok = upload_run(s_buf.up, valid && force_upload);
            (void)ok;
            valid = load_header();    /* after EXIT (valid video) or a committed upload: play it */
            force_upload = false;
        }
        title_card();
        do {
            power_check();
        } while (play_once());        /* EXIT and the end of the video both start again from frame 0 */
        bk_snd_close();
        valid = false;                /* unplayable video stream: ask for a new one */
    }
}
