/* CYBER-5RH v4.6 startup.c; the libc helpers are marked "used": with this small LTO image GCC may emit a
 * memset/memcpy call during code generation after LTO dropped the (then unreferenced) definition. */
#include <stdint.h>
#include <stddef.h>
#include "at32f421.h"

__attribute__((used, noinline, optimize("no-tree-loop-distribute-patterns")))
void *memset(void *dst, int c, size_t n) {
    uint8_t *p = (uint8_t *)dst;
    while (n--) *p++ = (uint8_t)c;
    return dst;
}

__attribute__((used, noinline, optimize("no-tree-loop-distribute-patterns")))
void *memcpy(void *dst, const void *src, size_t n) {
    uint8_t *d = (uint8_t *)dst;
    const uint8_t *s = (const uint8_t *)src;
    while (n--) *d++ = *s++;
    return dst;
}

__attribute__((used, noinline, optimize("no-tree-loop-distribute-patterns")))
void *memmove(void *dst, const void *src, size_t n) {
    uint8_t *d = (uint8_t *)dst;
    const uint8_t *s = (const uint8_t *)src;
    if (d < s) {
        while (n--) *d++ = *s++;
    } else if (d > s) {
        d += n; s += n;
        while (n--) *--d = *--s;
    }
    return dst;
}

__attribute__((used, noinline, optimize("no-tree-loop-distribute-patterns")))
size_t strlen(const char *s) {
    size_t n = 0;
    while (s[n]) n++;
    return n;
}

extern uint32_t _estack;
extern uint32_t _sidata, _sdata, _edata;
extern uint32_t _sbss, _ebss;

extern int main(void);
extern void USART1_IRQHandler(void);
extern void TMR6_GLOBAL_IRQHandler(void);

/* Any fault or unexpected exception resets the MCU instead of hanging: a hung core would leave the
 * power latch on and could leave the BK4819 keyed in TX; after reset, boot re-inits the BK4819 to RX. */
void Default_Handler(void) {
    __asm__ volatile("dsb" ::: "memory");
    SCB->AIRCR = SCB_AIRCR_SYSRESET;
    while (1) {
        __asm__ volatile("nop");
    }
}

void Reset_Handler(void) {
    /* Disable SysTick and all NVIC IRQs left enabled by stock bootloader */
    SYSTICK->CTRL = 0;
    for (uint32_t i = 0; i < 8; i++) {
        NVIC_ICER[i] = 0xFFFFFFFFUL;
        NVIC_ICPR[i] = 0xFFFFFFFFUL;
    }
    /* Never remove: the KDH bootloader jumps here with PRIMASK=1 ("cpsid i") and leaves SysTick
     * running with TICKINT (CTRL=7, 1 ms period at its 48 MHz clock; measured with the real bootloader
     * in the emulator: not yet pending at entry, but it can become pending before SysTick is stopped
     * above). A pending SysTick/PendSV left here would vector to Default_Handler (system reset) as soon
     * as hal_init() executes "cpsie i" -> a reset loop. */
    SCB->ICSR = SCB_ICSR_PENDCLR;

    /* Relocate vector table to application base 0x08001000 */
    SCB->VTOR = 0x08001000UL;

    /* Copy .data from FLASH to RAM */
    uint32_t *src = &_sidata;
    uint32_t *dst = &_sdata;
    while (dst < &_edata) {
        *dst++ = *src++;
    }

    /* Zero .bss */
    dst = &_sbss;
    while (dst < &_ebss) {
        *dst++ = 0;
    }

    main();

    while (1) {
        __asm__ volatile("wfi");
    }
}

/* The table ends at IRQ27 (USART1), the highest IRQ this firmware enables (only IRQ17 TMR6 and IRQ27
 * USART1 are ever enabled; Reset_Handler disables and clears all others), so IRQ28..36 need no
 * slots. Placement at 0x08001000 is unchanged. */
__attribute__((section(".isr_vector"), used))
const uint32_t g_pfnVectors[16 + 28] = {
    (uint32_t)&_estack,         /* 0: Initial Stack Pointer */
    (uint32_t)Reset_Handler,    /* 1: Reset */
    (uint32_t)Default_Handler,  /* 2: NMI */
    (uint32_t)Default_Handler,  /* 3: HardFault */
    (uint32_t)Default_Handler,  /* 4: MemManage */
    (uint32_t)Default_Handler,  /* 5: BusFault */
    (uint32_t)Default_Handler,  /* 6: UsageFault */
    0, 0, 0, 0,                 /* 7..10: Reserved */
    (uint32_t)Default_Handler,  /* 11: SVCall */
    (uint32_t)Default_Handler,  /* 12: DebugMon */
    0,                          /* 13: Reserved */
    (uint32_t)Default_Handler,  /* 14: PendSV */
    (uint32_t)Default_Handler,  /* 15: SysTick */
    /* AT32F421 peripheral IRQ0..IRQ27 (IRQ17 = TMR6 1 ms tick, IRQ27 = USART1) */
    [16 ... 32] = (uint32_t)Default_Handler,
    [33]        = (uint32_t)TMR6_GLOBAL_IRQHandler,
    [34 ... 42] = (uint32_t)Default_Handler,
    [43]        = (uint32_t)USART1_IRQHandler
};
