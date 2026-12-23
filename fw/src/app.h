#ifndef APP_H
#define APP_H

#include <stdint.h>
#include <stdbool.h>

#define BA_VERSION_STR "V2.1"   /* build.ps1 -Version must match */

/* main.c: power knob check. Call often (every loop pass, between long operations). When the knob has read
 * OFF for 50 ms it silences the speaker, powers the BK4819 down and releases the power latch (no return). */
void power_check(void);

/* upload.c: upload mode (SPEC "Upload protocol"). buf: >= UPLOAD_BUF_SIZE bytes of scratch RAM.
 * can_exit: a valid video exists, EXIT returns to it. Returns true after a verified upload (play it),
 * false when the user pressed EXIT. */
#define UPLOAD_BUF_SIZE (4U + 4096U + 64U)
bool upload_run(uint8_t *buf, bool can_exit);

/* Small UI helpers (main.c) */
void ui_u32(char *out, uint32_t v);          /* decimal, no padding */

#endif /* APP_H */
