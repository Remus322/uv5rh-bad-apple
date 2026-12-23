#ifndef NORS_H
#define NORS_H

#include <stdint.h>
#include <stdbool.h>

/* External NOR (XMC 25QH16C, 2 MB, SPI1 @ 15 MHz).
 *
 * Video window: the ONLY region this firmware ever erases or programs. 0x000000..0x00FFFF holds stock
 * settings and the factory calibration (0xF000, read-only), 0x1F0000.. the user's CYBER-5RH data. */
#define NOR_SIZE       0x200000UL
#define NOR_VID_BASE   0x010000UL
#define NOR_VID_END    0x1F0000UL               /* exclusive */
#define NOR_VID_MAX    (NOR_VID_END - NOR_VID_BASE) /* 1,966,080 B */

/* Plain read (command 0x03), any address; reads are clamped at the end of the chip. */
void nor_read(uint32_t addr, uint8_t *buf, uint32_t len);

/* Buffered sequential reader (SPEC API, used by vdec.c). nors_byte() past the end of the chip returns 0xFF. */
void    nors_open(uint32_t addr);
uint8_t nors_byte(void);
/* Called by nors_byte() right after each buffer refill (every 256 bytes); main.c uses it to keep the audio
 * scheduler running while the video decoder works. Must not use nors_*. */
void    nors_refill_hook(void);

/* Guarded erase/program: every call refuses (returns false, touches nothing) unless the whole range lies
 * inside NOR_VID_BASE <= addr < NOR_VID_END. Busy polling (RDSR) is bounded (~3.5 s). */
bool nor_erase_4k(uint32_t addr);           /* 0x20, addr 4 KB aligned */
bool nor_erase_64k(uint32_t addr);          /* 0xD8, addr 64 KB aligned */
bool nor_program(uint32_t addr, const uint8_t *buf, uint32_t len); /* 0x02, split at 256 B pages */
bool nor_verify(uint32_t addr, const uint8_t *buf, uint32_t len);  /* read back and compare */

#endif /* NORS_H */
