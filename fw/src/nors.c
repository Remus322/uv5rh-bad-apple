#include "nors.h"
#include "hal.h"

/* NOR command layer. Read path from CYBER hal_nor_read(); the erase/program path is CYBER's
 * hal_nor_erase_sector_safe()/hal_nor_write_safe() with the window moved to the video area and a 64 KB
 * block erase added. This file is the only place in the firmware that sends 0x06/0x20/0xD8/0x02. */

static void nor_cmd_addr(uint8_t cmd, uint32_t addr) {
    hal_nor_cs_low();
    (void)hal_spi1_xfer(cmd);
    (void)hal_spi1_xfer((uint8_t)(addr >> 16));
    (void)hal_spi1_xfer((uint8_t)(addr >> 8));
    (void)hal_spi1_xfer((uint8_t)addr);
}

void nor_read(uint32_t addr, uint8_t *buf, uint32_t len) {
    if (addr >= NOR_SIZE) {
        for (uint32_t i = 0; i < len; i++) buf[i] = 0xFFU;
        return;
    }
    uint32_t n = len;
    if (n > NOR_SIZE - addr) n = NOR_SIZE - addr;
    nor_cmd_addr(0x03U, addr);
    for (uint32_t i = 0; i < n; i++) buf[i] = hal_spi1_xfer(0x00U);
    hal_nor_cs_high();
    for (uint32_t i = n; i < len; i++) buf[i] = 0xFFU;
}

/* ---- buffered sequential reader ---- */
#define NORS_BUF 256U
static struct {
    uint32_t next;   /* NOR address of the next refill */
    uint32_t pos;
    uint8_t  buf[NORS_BUF];
} s_rd;

void nors_open(uint32_t addr) {
    s_rd.next = addr;
    s_rd.pos  = NORS_BUF;
}

uint8_t nors_byte(void) {
    if (s_rd.pos >= NORS_BUF) {
        nor_read(s_rd.next, s_rd.buf, NORS_BUF);
        s_rd.next += NORS_BUF;
        s_rd.pos = 0U;
        nors_refill_hook();
    }
    return s_rd.buf[s_rd.pos++];
}

/* ---- guarded erase / program ---- */
static bool in_window(uint32_t addr, uint32_t len) {
    return addr >= NOR_VID_BASE && addr < NOR_VID_END && len != 0UL && len <= (NOR_VID_END - addr);
}

static void nor_write_enable(void) {
    hal_nor_cs_low();
    (void)hal_spi1_xfer(0x06U);
    hal_nor_cs_high();
}

/* RDSR until WIP clears. ~3.5 us per poll x 1e6 polls ~= 3.5 s (64 KB erase: typ 0.15 s, max ~2 s). */
static bool nor_wait_ready(void) {
    for (uint32_t i = 0; i < 1000000UL; i++) {
        hal_nor_cs_low();
        (void)hal_spi1_xfer(0x05U);
        uint8_t sr = hal_spi1_xfer(0x00U);
        hal_nor_cs_high();
        if ((sr & 0x01U) == 0U) return true;
    }
    return false;
}

static bool nor_erase(uint8_t cmd, uint32_t addr, uint32_t size) {
    if ((addr & (size - 1UL)) != 0UL || !in_window(addr, size)) return false;
    nor_write_enable();
    nor_cmd_addr(cmd, addr);
    hal_nor_cs_high();
    return nor_wait_ready();
}

bool nor_erase_4k(uint32_t addr)  { return nor_erase(0x20U, addr, 0x1000UL); }
bool nor_erase_64k(uint32_t addr) { return nor_erase(0xD8U, addr, 0x10000UL); }

bool nor_program(uint32_t addr, const uint8_t *buf, uint32_t len) {
    if (buf == (const uint8_t *)0 || !in_window(addr, len)) return false;
    while (len != 0UL) {
        uint32_t chunk = 256UL - (addr & 0xFFUL);   /* page program never crosses a 256 B page */
        if (chunk > len) chunk = len;
        nor_write_enable();
        nor_cmd_addr(0x02U, addr);
        for (uint32_t i = 0; i < chunk; i++) (void)hal_spi1_xfer(buf[i]);
        hal_nor_cs_high();
        if (!nor_wait_ready()) return false;
        addr += chunk;
        buf  += chunk;
        len  -= chunk;
    }
    return true;
}

bool nor_verify(uint32_t addr, const uint8_t *buf, uint32_t len) {
    nor_cmd_addr(0x03U, addr);
    bool ok = true;
    for (uint32_t i = 0; i < len; i++) {
        if (hal_spi1_xfer(0x00U) != buf[i]) ok = false;
    }
    hal_nor_cs_high();
    return ok;
}
