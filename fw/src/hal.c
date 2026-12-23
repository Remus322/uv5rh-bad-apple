#include <stddef.h>
#include "hal.h"
#include "at32f421.h"

/* Trimmed copy of CYBER-5RH v4.6 hal.c (hardware-verified clock, pins, SPI, USART, keypad, power latch). */

__attribute__((noinline))
static void gpio_field(volatile uint32_t *reg, uint32_t shift, uint32_t mask, uint32_t val) {
    *reg = (*reg & ~(mask << shift)) | ((val & mask) << shift);
}

void gpio_mode(GPIO_Type *g, uint8_t pin, uint8_t mode) {
    gpio_field(&g->CFGR, (uint32_t)pin * 2U, 3UL, mode);
}

void gpio_pull(GPIO_Type *g, uint8_t pin, uint8_t pull) {
    gpio_field(&g->PULL, (uint32_t)pin * 2U, 3UL, pull);
}

void gpio_mux(GPIO_Type *g, uint8_t pin, uint8_t af) {
    gpio_field(&g->MUXL + (pin >> 3), (uint32_t)(pin & 7U) * 4U, 15UL, af);
}

/* slot: 4 kHz interrupt counter, ms: milliseconds, both written only by TMR6_GLOBAL_IRQHandler.
 * USART1 RX ring (256 B, 8-bit indices wrap naturally), written by USART1_IRQHandler. */
#define UART_RX_CAP 256U
static struct {
    volatile uint32_t ms;       /* first: the emulator's idle detection watches it */
    volatile uint32_t slot;
    volatile uint8_t  uart_head;
    volatile uint8_t  uart_tail;
    volatile uint8_t  uart_rx[UART_RX_CAP];
} s_hal;

/* PA10 is also the PTT contact: a PTT press shows up as a 0x00 frame with a framing error. Framing-error
 * frames are dropped (this firmware ignores PTT completely: it never transmits). */
void USART1_IRQHandler(void) {
    uint32_t sts = USART1->STS;
    uint8_t  b   = (uint8_t)(USART1->DT & 0xFFUL); /* STS-then-DT read clears RDBF/ROERR/FERR/NERR */
    if ((sts & USART_STS_RDBF) == 0UL || (sts & USART_STS_FERR) != 0UL) {
        return;
    }
    uint8_t nxt = (uint8_t)(s_hal.uart_head + 1U);
    if (nxt != s_hal.uart_tail) {
        s_hal.uart_rx[s_hal.uart_head] = b;
        s_hal.uart_head = nxt;
    }
}

void hal_uart_putc(char c) {
    while ((USART1->STS & USART_STS_TDBE) == 0UL) {}
    USART1->DT = (uint32_t)(uint8_t)c;
}

void hal_uart_puts(const char *s) {
    while (*s != '\0') hal_uart_putc(*s++);
}

bool hal_uart_getc(uint8_t *out) {
    uint8_t t = s_hal.uart_tail;
    if (s_hal.uart_head == t) return false;
    *out = s_hal.uart_rx[t];
    s_hal.uart_tail = (uint8_t)(t + 1U);
    return true;
}

/* 5x4 keypad lookup table verified against bf-5rh-firmware-open & stock 5RH_BK */
static const key_id_t s_key_table[5][4] = {
    { KEY_AB,   KEY_VM,   KEY_BAND, KEY_SIDE1 },
    { KEY_1,    KEY_2,    KEY_3,    KEY_STAR  },
    { KEY_4,    KEY_5,    KEY_6,    KEY_0     },
    { KEY_7,    KEY_8,    KEY_9,    KEY_HASH  },
    { KEY_UP,   KEY_DOWN, KEY_MENU, KEY_EXIT  },
};

#define KEY_Q_CAP 4U
static struct {
    uint32_t last_poll;
    key_id_t raw_prev;
    key_id_t stable;
    uint8_t  q_rd;
    uint8_t  q_wr;
    key_id_t q[KEY_Q_CAP];
} s_kp;

static void configure_clock_120mhz(void) {
    if (((CRM->CFG >> 2) & 3UL) != 0UL) {
        CRM->CFG = (CRM->CFG & ~3UL);
        while (((CRM->CFG >> 2) & 3UL) != 0UL) {}
    }
    if (CRM->CTRL & CRM_CTRL_PLLEN) {
        CRM->CTRL &= ~CRM_CTRL_PLLEN;
        while (CRM->CTRL & CRM_CTRL_PLLSTBL) {}
    }
    CRM->CTRL |= CRM_CTRL_HICKEN;
    while (!(CRM->CTRL & CRM_CTRL_HICKSTBL)) {}

    CRM->CTRL |= CRM_CTRL_HEXTEN;
    while (!(CRM->CTRL & CRM_CTRL_HEXTSTBL)) {}

    FLASH_CTRL->PSR = 0x153UL; /* flash wait states for 120 MHz */

    /* PLLRCS=1 (HEXT), PLLHEXTDIV=1 (HEXT/2=8MHz), PLLMULT x15 = 120MHz */
    uint32_t cfg = CRM->CFG;
    cfg &= ~((1UL << 16) | (1UL << 17) | (0xFUL << 18) | (3UL << 29));
    cfg |= (1UL << 16) | (1UL << 17) | (0xDUL << 18);
    CRM->CFG = cfg;

    CRM->CTRL |= CRM_CTRL_PLLEN;
    while (!(CRM->CTRL & CRM_CTRL_PLLSTBL)) {}

    CRM->CFG = (CRM->CFG & ~3UL) | 2UL;
    while (((CRM->CFG >> 2) & 3UL) != 2UL) {}
}

/* SysTick one-shot busy-wait (no interrupt), us <= 139,810. Every caller passes <= 2 ms. */
void hal_delay_us(uint32_t us) {
    SYSTICK->CTRL = 0;
    if (us == 0UL) return;
    SYSTICK->LOAD = us * (SCLK_HZ / 1000000UL) - 1UL;
    SYSTICK->VAL  = 0;
    SYSTICK->CTRL = 5UL; /* ENABLE | CLKSOURCE(core) */
    uint32_t c;
    do { c = SYSTICK->CTRL; } while ((c & (1UL << 16)) == 0UL); /* one read per check: it clears COUNTFLAG */
    SYSTICK->CTRL = 0;
}

void hal_delay_ms(uint32_t ms) {
    while (ms--) {
        hal_delay_us(1000UL);
    }
}

/* 4 kHz. The flag is cleared and the counters advanced before the hook, so a long hook (audio: up to ~0.1 ms,
 * audio.c) never loses a tick, and the main loop always sees consistent counters (it cannot run in between). No
 * branch before the hook: it always starts at the same delay after the overflow. hal_delay_us() stays correct:
 * COUNTFLAG is sticky, a delay interrupted by the hook only ends later. */
void TMR6_GLOBAL_IRQHandler(void) {
    TMR6->ISTS = 0UL;
    uint32_t slot = s_hal.slot + 1UL;
    s_hal.slot = slot;
    s_hal.ms += ((slot & 3UL) - 1UL) >> 31;         /* +1 every fourth time */
    hal_tick_hook(slot);
}

__attribute__((noinline))
uint32_t hal_millis(void) {
    return s_hal.ms;
}

/* TMR6 counts 25 us steps 0..9 between overflows. If the counter has wrapped but its IRQ has not run yet (OVFIF
 * still set: interrupts briefly masked, or the read raced the overflow), slot is one behind: add the pending one.
 * Re-read when the slot counter or the flag changed during the sample. */
uint32_t hal_ticks100(void) {
    uint32_t q, ms, c, f;
    for (;;) {
        q  = s_hal.slot;
        ms = s_hal.ms;
        f  = TMR6->ISTS & 1UL;
        c  = TMR6->CVAL;
        if (q == s_hal.slot && f == (TMR6->ISTS & 1UL)) break;
    }
    return ms * 10UL + (((q & 3UL) + f) * 10UL + c) / 4UL;
}

/* ST7735 SPI2 clock divider: 2 = /8 = 15 MHz. 30 MHz gave a white screen on the author's radio: never raise it. */
#define LCD_SPI2_MDIV 2UL

/* Board pin table (CYBER v4.6, unchanged), applied in order by hal_init() (one uint16_t per pin):
 *   [3:0] pin   [6:4] port (A=0 B=1 C=2 F=5)   [8:7] mode (0 in, 1 out, 2 AF, 3 analog)
 *   [10:9] pull (0 none, 1 up)   [13:11] AF number   [14] drive initial level   [15] level is low */
#define PD_PIN(port, pin, mode, pull, af) \
    ((uint16_t)((pin) | ((port) << 4) | ((mode) << 7) | ((pull) << 9) | ((af) << 11)))
#define PD_DRIVE  (1U << 14)
#define PD_LOW    (1U << 15)
#define P_IN_PU(port, pin)   PD_PIN(port, pin, 0U, 1U, 0U)
#define P_ANALOG(port, pin)  PD_PIN(port, pin, 3U, 0U, 0U)
#define P_AF(port, pin, af, pull) PD_PIN(port, pin, 2U, pull, af)
#define P_OUT_HI(port, pin)  ((uint16_t)(PD_PIN(port, pin, 1U, 0U, 0U) | PD_DRIVE))
#define P_OUT_LO(port, pin)  ((uint16_t)(PD_PIN(port, pin, 1U, 0U, 0U) | PD_DRIVE | PD_LOW))
#define PORT_A 0U
#define PORT_B 1U
#define PORT_C 2U
#define PORT_F 5U

static const uint16_t k_pins[] = {
    P_ANALOG(PORT_A, 0U), P_ANALOG(PORT_A, 1U),
    /* Power knob PB0 (in PU, high when knob off), Side2 PA15 (in PU) */
    P_IN_PU(PORT_B, 0U), P_IN_PU(PORT_A, 15U),
    /* LEDs PA13 (TX), PA14 (RX) off, Backlight PA4 (TMR14_CH1 AF4), Flashlight PF7 off, Speaker PB7 muted */
    P_OUT_LO(PORT_A, 13U), P_OUT_LO(PORT_A, 14U), P_AF(PORT_A, 4U, 4U, 0U),
    P_OUT_LO(PORT_F, 7U), P_OUT_LO(PORT_B, 7U),
    /* BK4819 3-wire: PA2 (SCK), PA3 (SDA), PC13 (SCN idle high), PC14, PC15 (RDA SCL idle high) */
    P_OUT_LO(PORT_A, 2U), P_OUT_LO(PORT_A, 3U),
    P_OUT_HI(PORT_C, 13U), P_OUT_HI(PORT_C, 14U), P_OUT_HI(PORT_C, 15U),
    /* NOR SPI1: PA8 (CS idle high), PA5 (SCK), PA6 (MISO), PA7 (MOSI) AF0 */
    P_OUT_HI(PORT_A, 8U), P_AF(PORT_A, 5U, 0U, 0U), P_AF(PORT_A, 6U, 0U, 0U), P_AF(PORT_A, 7U, 0U, 0U),
    /* ST7735 SPI2: PB2 (CS), PB12 (RST), PB14 (DC), PB13 (SCK AF0), PB15 (MOSI AF0) */
    P_OUT_HI(PORT_B, 2U), P_OUT_HI(PORT_B, 12U), P_OUT_HI(PORT_B, 14U),
    P_AF(PORT_B, 13U, 0U, 0U), P_AF(PORT_B, 15U, 0U, 0U),
    /* Keypad: PB8-11 outputs (idle high), PB3-6 inputs pull-up */
    P_OUT_HI(PORT_B, 8U), P_OUT_HI(PORT_B, 9U), P_OUT_HI(PORT_B, 10U), P_OUT_HI(PORT_B, 11U),
    P_IN_PU(PORT_B, 3U), P_IN_PU(PORT_B, 4U), P_IN_PU(PORT_B, 5U), P_IN_PU(PORT_B, 6U),
    /* K1 USART1: PA9 TX (AF1), PA10 RX/PTT (AF1 PU) */
    P_AF(PORT_A, 9U, 1U, 0U), P_AF(PORT_A, 10U, 1U, 1U),
};

void hal_init(void) {
    /* 1. Latch PF6 HIGH at once so the radio stays powered */
    CRM->AHBEN |= CRM_AHBEN_GPIOFEN;
    (void)CRM->AHBEN;
    gpio_mode(GPIOF, 6, 1);
    gpio_set(GPIOF, 6);

    configure_clock_120mhz();

    CRM->AHBEN  |= CRM_AHBEN_GPIOAEN | CRM_AHBEN_GPIOBEN | CRM_AHBEN_GPIOCEN | CRM_AHBEN_GPIOFEN;
    CRM->APB2EN |= CRM_APB2EN_SPI1EN | CRM_APB2EN_USART1EN;
    CRM->APB1EN |= CRM_APB1EN_SPI2EN | CRM_APB1EN_TMR6EN | CRM_APB1EN_TMR14EN;
    (void)CRM->AHBEN;

    /* TMR6: 40 kHz count, overflow IRQ every 10 counts = 250 us */
    TMR6->CTRL1 = 0;
    TMR6->DIV   = 2999UL;
    TMR6->PR    = 9UL;
    TMR6->SWEVT = 1UL;
    TMR6->ISTS  = 0UL;
    TMR6->IDEN  = 1UL;
    TMR6->CTRL1 = 1UL;

    /* TMR14_CH1 PWM on PA4 @ 1.2 kHz: backlight */
    TMR14->CTRL1 = 0;
    TMR14->DIV   = 999UL;
    TMR14->PR    = 99UL;
    TMR14->CM1   = 0x0068UL;
    TMR14->CCTRL = 0x0001UL;
    TMR14->C1DT  = 0UL;
    TMR14->SWEVT = 1UL;
    TMR14->CTRL1 = 0x81UL;

    for (uint32_t i = 0; i < (sizeof(k_pins) / sizeof(k_pins[0])); i++) {
        uint32_t d   = k_pins[i];
        GPIO_Type *g = (GPIO_Type *)(0x48000000UL + ((d >> 4) & 7UL) * 0x400UL);
        uint32_t pin = d & 15UL;
        if (d & PD_DRIVE) {
            g->SCR = 1UL << (pin + ((d >> 11) & 16UL));
        }
        gpio_mux(g, (uint8_t)pin, (uint8_t)((d >> 11) & 7UL));
        gpio_pull(g, (uint8_t)pin, (uint8_t)(d >> 9));
        gpio_mode(g, (uint8_t)pin, (uint8_t)(d >> 7));
    }

    USART1->BAUDR = SCLK_HZ / 115200UL;
    USART1->CTRL2 = 0UL;
    USART1->CTRL3 = 0UL;
    USART1->CTRL1 = (1UL << 13) | (1UL << 5) | (1UL << 3) | (1UL << 2); /* UEN | RDBFIEN | TEN | REN */
    NVIC_ISER[0]  = (1UL << 27) | (1UL << 17);
    __asm__ volatile("cpsie i" ::: "memory");

    /* NOR SPI1 Mode 0, /8 -> 15 MHz (as CYBER v4.5+) */
    SPI1->CTRL2 = 0;
    SPI1->CTRL1 = SPI_CTRL1_MSTEN | (2UL << 3) | SPI_CTRL1_SWCSEN | SPI_CTRL1_SWCSIL | SPI_CTRL1_SPIEN;

    /* LCD SPI2 Mode 0, /8 -> 15 MHz */
    SPI2->CTRL2 = 0;
    SPI2->CTRL1 = SPI_CTRL1_MSTEN | (LCD_SPI2_MDIV << 3) | SPI_CTRL1_SWCSEN | SPI_CTRL1_SWCSIL | SPI_CTRL1_SPIEN;
}

bool hal_power_key_pressed(void)  { return gpio_read(GPIOB, 0); }

void hal_power_off(void) {
    hal_set_speaker(false);
    hal_set_leds(false, false);
    hal_set_backlight(false);
    gpio_clr(GPIOF, 6); /* release the power latch */
    /* If the rail does not collapse because the knob came back ON, reboot (CYBER behaviour). */
    for (;;) {
        __asm__ volatile("wfi");
        if (!hal_power_key_pressed()) {
            hal_delay_ms(20U);
            if (!hal_power_key_pressed()) {
                Default_Handler();
            }
        }
    }
}

void hal_set_backlight(bool on) { TMR14->C1DT = on ? 100UL : 0UL; }
void hal_set_speaker(bool on)   { gpio_write(GPIOB, 7, on); }
void hal_set_leds(bool red, bool green) {     /* active high; SCR: low half sets, high half clears */
    GPIOA->SCR = (red ? 1UL << 13 : 1UL << 29) | (green ? 1UL << 14 : 1UL << 30);
}

void hal_lcd_cs(bool high)      { gpio_write(GPIOB, 2, high); }
void hal_lcd_dc(bool data_mode) { gpio_write(GPIOB, 14, data_mode); }
void hal_lcd_rst(bool high)     { gpio_write(GPIOB, 12, high); }

void hal_spi2_write(uint8_t b) {
    while ((SPI2->STS & SPI_STS_TDBE) == 0UL) {}
    SPI2->DT = b;
}

_Static_assert(__builtin_offsetof(SPI_Type, STS) == 8U && __builtin_offsetof(SPI_Type, DT) == 12U,
               "hal_spi2_put8() register offsets");

/* TDBE first, then BF: CS/DC never change before the last byte is clocked out. */
void hal_spi2_wait_idle(void) {
    while ((SPI2->STS & SPI_STS_TDBE) == 0UL) {}
    while (SPI2->STS & SPI_STS_BF) {}
}

uint8_t hal_spi1_xfer(uint8_t b) {
    while ((SPI1->STS & SPI_STS_TDBE) == 0UL) {}
    SPI1->DT = b;
    while ((SPI1->STS & SPI_STS_RDBF) == 0UL) {}
    return (uint8_t)SPI1->DT;
}

void hal_nor_cs_low(void) { gpio_clr(GPIOA, 8); }

void hal_nor_cs_high(void) {
    while (SPI1->STS & SPI_STS_BF) {}
    gpio_set(GPIOA, 8);
    hal_delay_us(2);
}

/* Keypad scanner (verified against bf-5rh-firmware-open & stock 5RH_BK) */
key_id_t hal_keypad_raw(void) {
    if (!gpio_read(GPIOA, 15)) return KEY_SIDE2;

    key_id_t k = KEY_NONE;
    for (uint32_t phase = 0; phase < 5U; phase++) {
        GPIOB->SCR = 0x0F00UL;
        if (phase >= 1U) {
            GPIOB->CLR = (1UL << (7U + phase));
        }
        hal_delay_us(6);
        uint32_t rows = ((~GPIOB->IDT) >> 3) & 0x0FUL;
        if (rows != 0UL) {
            k = s_key_table[phase][__builtin_ctz(rows)];
            break;
        }
    }
    GPIOB->SCR = 0x0F00UL;
    return k;
}

/* 8 ms poll; a key is confirmed when two consecutive samples agree; one event per new press. */
void hal_keypad_poll(void) {
    uint32_t now = hal_millis();
    if ((now - s_kp.last_poll) < 8UL) return;
    s_kp.last_poll = now;

    key_id_t raw = hal_keypad_raw();
    if (raw != s_kp.raw_prev) {
        s_kp.raw_prev = raw;
        return;
    }
    if (raw == s_kp.stable) return;
    s_kp.stable = raw;
    if (raw != KEY_NONE) {
        uint8_t wr = s_kp.q_wr;
        if ((uint8_t)(wr - s_kp.q_rd) >= KEY_Q_CAP) s_kp.q_rd++;
        s_kp.q[wr & (KEY_Q_CAP - 1U)] = raw;
        s_kp.q_wr = (uint8_t)(wr + 1U);
    }
}

void hal_keypad_flush(void) {
    key_id_t k = hal_keypad_raw();
    s_kp.q_rd     = s_kp.q_wr;
    s_kp.raw_prev = k;
    s_kp.stable   = k;
}

key_id_t hal_keypad_pop(void) {
    uint8_t rd = s_kp.q_rd;
    if (rd == s_kp.q_wr) return KEY_NONE;
    key_id_t k = s_kp.q[rd & (KEY_Q_CAP - 1U)];
    s_kp.q_rd = (uint8_t)(rd + 1U);
    return k;
}
