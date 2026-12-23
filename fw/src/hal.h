#ifndef HAL_H
#define HAL_H

/* Bad Apple player HAL: trimmed from CYBER-5RH v4.6 hal.c (same clock, pin table, SysTick delays, TMR6 tick,
 * SPI2 LCD @ 15 MHz, SPI1 set-up, USART1 RX ring, keypad, power knob/latch, backlight, speaker amp).
 * Removed: factory cal, ADC/battery, PTT logic, internal flash (never written by this firmware), LEDs API.
 * The NOR command layer (read + guarded erase/program) lives in nors.c. */

#include <stdint.h>
#include <stdbool.h>

typedef enum {
    KEY_NONE = 0,
    KEY_0, KEY_1, KEY_2, KEY_3, KEY_4, KEY_5, KEY_6, KEY_7, KEY_8, KEY_9,
    KEY_STAR, KEY_HASH,
    KEY_MENU, KEY_EXIT,
    KEY_UP, KEY_DOWN,
    KEY_VM, KEY_AB, KEY_BAND,
    KEY_SIDE1, KEY_SIDE2
} key_id_t;

void     hal_init(void);
void     hal_delay_us(uint32_t us);   /* us <= 139,810 (one SysTick reload); longer: hal_delay_ms() */
void     hal_delay_ms(uint32_t ms);
uint32_t hal_millis(void);            /* ms since boot (every fourth TMR6 interrupt, 4 kHz) */
void     hal_tick_hook(uint32_t slot); /* provided by audio.c, called from the TMR6 interrupt every 250 us with its
                                       * running number (hal_millis() == slot / 4), first thing and always at the same
                                       * delay: must not use SysTick delays, SPI1 or SPI2 */
uint32_t hal_ticks100(void);          /* 100 us units, same clock as hal_millis() (may step back <= 0.25 ms around
                                       * an overflow whose IRQ is still pending: compare signed) */

/* Power & board */
bool     hal_power_key_pressed(void); /* PB0 high = knob turned OFF */
void     hal_power_off(void) __attribute__((noreturn));
void     hal_set_backlight(bool on);
void     hal_set_speaker(bool on);    /* PB7 external speaker amplifier */
void     hal_set_leds(bool red, bool green); /* PA13 (TX LED) / PA14 (RX LED), both in one write; interrupt-safe */

/* SPI2 (LCD) */
void     hal_lcd_cs(bool high);
void     hal_lcd_dc(bool data_mode);
void     hal_lcd_rst(bool high);
void     hal_spi2_write(uint8_t b);
void     hal_spi2_wait_idle(void);
#if defined(__arm__)
static inline __attribute__((always_inline)) void hal_spi2_put8(uint8_t b) {
    volatile uint32_t *const spi2 = (volatile uint32_t *)0x40003800UL;  /* SPI2: [2] = STS, [3] = DT */
    while ((spi2[2] & 0x02UL) == 0UL) {}                                 /* STS.TDBE */
    spi2[3] = (uint32_t)b;
}
#else
#define hal_spi2_put8(b) hal_spi2_write(b)
#endif

/* SPI1 (NOR) raw byte transfer + chip select, used only by nors.c */
uint8_t  hal_spi1_xfer(uint8_t b);
void     hal_nor_cs_low(void);
void     hal_nor_cs_high(void);       /* waits for the shifter, raises CS, 2 us CS-high time */

/* K1 USART1 (PA9 TX / PA10 RX @ 115200 8N1) */
void     hal_uart_putc(char c);
void     hal_uart_puts(const char *s);
bool     hal_uart_getc(uint8_t *out);

/* Keypad: hal_keypad_poll() (8 ms gate) queues one event per new press; no long press / repeat here. */
void     hal_keypad_poll(void);
key_id_t hal_keypad_pop(void);        /* KEY_NONE when the queue is empty */
void     hal_keypad_flush(void);      /* drop the queue and ignore the key held now until released */
key_id_t hal_keypad_raw(void);

#endif /* HAL_H */
