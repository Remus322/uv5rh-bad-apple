#ifndef AT32F421_H
#define AT32F421_H

#include <stdint.h>
#include <stdbool.h>

#define __IO volatile

/* Core Cortex-M4 peripherals */
typedef struct {
    __IO uint32_t CTRL;
    __IO uint32_t LOAD;
    __IO uint32_t VAL;
    __IO uint32_t CALIB;
} SysTick_Type;

typedef struct {
    __IO uint32_t CPUID;
    __IO uint32_t ICSR;
    __IO uint32_t VTOR;
    __IO uint32_t AIRCR;
    __IO uint32_t SCR;
    __IO uint32_t CCR;
    __IO uint32_t SHP[3];
    __IO uint32_t SHCSR;
} SCB_Type;

#define SYSTICK     ((SysTick_Type *)0xE000E010UL)
#define SCB         ((SCB_Type *)0xE000ED00UL)
#define NVIC_ISER   ((__IO uint32_t *)0xE000E100UL)
#define NVIC_ICER   ((__IO uint32_t *)0xE000E180UL)
#define NVIC_ICPR   ((__IO uint32_t *)0xE000E280UL)

/* CRM (Clock & Reset Management) @ 0x40021000 */
typedef struct {
    __IO uint32_t CTRL;     /* 0x00 */
    __IO uint32_t CFG;      /* 0x04 */
    __IO uint32_t CLKINT;   /* 0x08 */
    __IO uint32_t APB2RST;  /* 0x0C */
    __IO uint32_t APB1RST;  /* 0x10 */
    __IO uint32_t AHBEN;    /* 0x14 */
    __IO uint32_t APB2EN;   /* 0x18 */
    __IO uint32_t APB1EN;   /* 0x1C */
    __IO uint32_t BPDC;     /* 0x20 */
    __IO uint32_t CTRLSTS;  /* 0x24 */
    __IO uint32_t AHBRST;   /* 0x28 */
    __IO uint32_t PLL;      /* 0x2C */
    __IO uint32_t MISC1;    /* 0x30 */
} CRM_Type;

/* FLASH controller @ 0x40022000 */
typedef struct {
    __IO uint32_t PSR;        /* 0x00 */
    __IO uint32_t UNLOCK;     /* 0x04 */
    __IO uint32_t USD_UNLOCK; /* 0x08 */
    __IO uint32_t STS;        /* 0x0C */
    __IO uint32_t CTRL;       /* 0x10 */
    __IO uint32_t ADDR;       /* 0x14 */
} FLASH_Type;

/* GPIO @ 0x48000000 + port*0x400 */
typedef struct {
    __IO uint32_t CFGR;     /* 0x00: 2 bits/pin (00=in, 01=out, 10=AF, 11=analog) */
    __IO uint32_t OMODE;    /* 0x04 */
    __IO uint32_t ODRVR;    /* 0x08 */
    __IO uint32_t PULL;     /* 0x0C: 2 bits/pin (00=none, 01=up, 10=down) */
    __IO uint32_t IDT;      /* 0x10 */
    __IO uint32_t ODT;      /* 0x14 */
    __IO uint32_t SCR;      /* 0x18: low 16=set, high 16=clear */
    __IO uint32_t WPR;      /* 0x1C */
    __IO uint32_t MUXL;     /* 0x20: pins 0..7 AF (4 bits/pin) */
    __IO uint32_t MUXH;     /* 0x24: pins 8..15 AF (4 bits/pin) */
    __IO uint32_t CLR;      /* 0x28: low 16=clear */
} GPIO_Type;

/* SPI @ 0x40013000 (SPI1) / 0x40003800 (SPI2) */
typedef struct {
    __IO uint32_t CTRL1;    /* 0x00 */
    __IO uint32_t CTRL2;    /* 0x04 */
    __IO uint32_t STS;      /* 0x08 */
    __IO uint32_t DT;       /* 0x0C */
} SPI_Type;

/* TMR14 @ 0x40002000 */
typedef struct {
    __IO uint32_t CTRL1;    /* 0x00 */
    __IO uint32_t RES0[2];  /* 0x04, 0x08 */
    __IO uint32_t IDEN;     /* 0x0C */
    __IO uint32_t ISTS;     /* 0x10 */
    __IO uint32_t SWEVT;    /* 0x14 */
    __IO uint32_t CM1;      /* 0x18 */
    __IO uint32_t RES1;     /* 0x1C */
    __IO uint32_t CCTRL;    /* 0x20 */
    __IO uint32_t CVAL;     /* 0x24 */
    __IO uint32_t DIV;      /* 0x28 */
    __IO uint32_t PR;       /* 0x2C */
    __IO uint32_t RES2;     /* 0x30 */
    __IO uint32_t C1DT;     /* 0x34 */
} TMR_Type;

/* ADC @ 0x40012400 */
typedef struct {
    __IO uint32_t STS;      /* 0x00 */
    __IO uint32_t CTRL1;    /* 0x04 */
    __IO uint32_t CTRL2;    /* 0x08 */
    __IO uint32_t SPT1;     /* 0x0C */
    __IO uint32_t SPT2;     /* 0x10 */
    __IO uint32_t PCDTO[4]; /* 0x14..0x20 */
    __IO uint32_t VMHB;     /* 0x24 */
    __IO uint32_t VMLB;     /* 0x28 */
    __IO uint32_t OSQ1;     /* 0x2C */
    __IO uint32_t OSQ2;     /* 0x30 */
    __IO uint32_t OSQ3;     /* 0x34 */
    __IO uint32_t PSQ;      /* 0x38 */
    __IO uint32_t PDT[4];   /* 0x3C..0x48 */
    __IO uint32_t ODT;      /* 0x4C */
} ADC_Type;

/* USART @ 0x40013800 (USART1) */
typedef struct {
    __IO uint32_t STS;      /* 0x00 */
    __IO uint32_t DT;       /* 0x04 */
    __IO uint32_t BAUDR;    /* 0x08 */
    __IO uint32_t CTRL1;    /* 0x0C */
    __IO uint32_t CTRL2;    /* 0x10 */
    __IO uint32_t CTRL3;    /* 0x14 */
} USART_Type;

#define CRM         ((CRM_Type *)0x40021000UL)
#define FLASH_CTRL  ((FLASH_Type *)0x40022000UL)
#define GPIOA       ((GPIO_Type *)0x48000000UL)
#define GPIOB       ((GPIO_Type *)0x48000400UL)
#define GPIOC       ((GPIO_Type *)0x48000800UL)
#define GPIOF       ((GPIO_Type *)0x48001400UL)
#define SPI1        ((SPI_Type *)0x40013000UL)
#define SPI2        ((SPI_Type *)0x40003800UL)
#define TMR6        ((TMR_Type *)0x40001000UL)
#define TMR14       ((TMR_Type *)0x40002000UL)
#define ADC         ((ADC_Type *)0x40012400UL)
#define USART1      ((USART_Type *)0x40013800UL)

/* CRM_CFG bits */
#define CRM_CFG_ADCDIV_L    (3UL << 14)
#define CRM_CFG_ADCDIV_H    (1UL << 28)

/* USART_STS bits */
#define USART_STS_FERR      (1UL << 1)
#define USART_STS_NERR      (1UL << 2)
#define USART_STS_ROERR     (1UL << 3)
#define USART_STS_RDBF      (1UL << 5)
#define USART_STS_TDBE      (1UL << 7)

/* CRM_CTRL bits */
#define CRM_CTRL_HICKEN     (1UL << 0)
#define CRM_CTRL_HICKSTBL   (1UL << 1)
#define CRM_CTRL_HEXTEN     (1UL << 16)
#define CRM_CTRL_HEXTSTBL   (1UL << 17)
#define CRM_CTRL_PLLEN      (1UL << 24)
#define CRM_CTRL_PLLSTBL    (1UL << 25)

/* CRM_AHBEN bits */
#define CRM_AHBEN_GPIOAEN   (1UL << 17)
#define CRM_AHBEN_GPIOBEN   (1UL << 18)
#define CRM_AHBEN_GPIOCEN   (1UL << 19)
#define CRM_AHBEN_GPIOFEN   (1UL << 22)

/* CRM_APB2EN bits */
#define CRM_APB2EN_ADCEN    (1UL << 9)
#define CRM_APB2EN_SPI1EN   (1UL << 12)
#define CRM_APB2EN_USART1EN (1UL << 14)

/* CRM_APB1EN bits */
#define CRM_APB1EN_TMR6EN   (1UL << 4)
#define CRM_APB1EN_TMR14EN  (1UL << 8)
#define CRM_APB1EN_SPI2EN   (1UL << 14)

/* SPI_CTRL1 bits */
#define SPI_CTRL1_MSTEN     (1UL << 2)
#define SPI_CTRL1_SPIEN     (1UL << 6)
#define SPI_CTRL1_SWCSIL    (1UL << 8)
#define SPI_CTRL1_SWCSEN    (1UL << 9)

/* SPI_STS bits */
#define SPI_STS_RDBF        (1UL << 0)
#define SPI_STS_TDBE        (1UL << 1)
#define SPI_STS_BF          (1UL << 7)

/* FLASH_STS / FLASH_CTRL bits (AT32F421 RM; same positions as STM32F1 FPEC) */
#define FLASH_STS_OBF       (1UL << 0)
#define FLASH_STS_PRGMERR   (1UL << 2)
#define FLASH_STS_EPPERR    (1UL << 4)
#define FLASH_STS_ODF       (1UL << 5)
#define FLASH_CTRL_FPRGM    (1UL << 0)
#define FLASH_CTRL_SECERS   (1UL << 1)
#define FLASH_CTRL_ERSTR    (1UL << 6)
#define FLASH_CTRL_OPLK     (1UL << 7)
#define FLASH_KEY1          0x45670123UL
#define FLASH_KEY2          0xCDEF89ABUL

/* SCB_AIRCR: VECTKEY | SYSRESETREQ */
#define SCB_AIRCR_SYSRESET  0x05FA0004UL
/* SCB_ICSR: PENDSVCLR | PENDSTCLR (write-1-to-clear; zero bits are ignored) */
#define SCB_ICSR_PENDCLR    ((1UL << 27) | (1UL << 25))

/* GPIO helper functions (non-inline in hal.c to save Flash) */
void gpio_mode(GPIO_Type *g, uint8_t pin, uint8_t mode);
void gpio_pull(GPIO_Type *g, uint8_t pin, uint8_t pull);
void gpio_mux(GPIO_Type *g, uint8_t pin, uint8_t af);

static inline void gpio_set(GPIO_Type *g, uint8_t pin) { g->SCR = (1UL << pin); }
static inline void gpio_clr(GPIO_Type *g, uint8_t pin) { g->CLR = (1UL << pin); }
static inline void gpio_write(GPIO_Type *g, uint8_t pin, bool high) {
    if (high) g->SCR = (1UL << pin); else g->CLR = (1UL << pin);
}
static inline bool gpio_read(GPIO_Type *g, uint8_t pin) {
    return (g->IDT & (1UL << pin)) != 0U;
}

/* Default exception handler (startup.c): resets the MCU. Also usable as a software reset. */
void Default_Handler(void) __attribute__((noreturn));

/* PRIMASK save/disable and restore (for state shared between main code and ISRs) */
static inline uint32_t irq_save(void) {
    uint32_t pm;
    __asm__ volatile("mrs %0, primask\n\tcpsid i" : "=r"(pm) :: "memory");
    return pm;
}
static inline void irq_restore(uint32_t pm) {
    __asm__ volatile("msr primask, %0" :: "r"(pm) : "memory");
}

#define SCLK_HZ 120000000UL

#endif /* AT32F421_H */
