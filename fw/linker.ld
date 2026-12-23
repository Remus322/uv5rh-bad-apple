/* Linker script for Artery AT32F421C8T7 (Baofeng UV-5RH / UV-5RM / 5RHBK)
 * 64KB total flash:
 *   0x08000000 - 0x08000FFF : 4KB stock KDH bootloader (UNTOUCHED)
 *   0x08001000 - 0x0800F7FF : 58KB application region (this firmware)
 *   0x0800F800 - 0x0800FBFF : 1KB internal Flash Page 62: legacy (v1.x) 30-channel memory page. Since v3.0 it is
 *                             only a READ-ONLY migration source; the 200-channel memory bank lives in external
 *                             NOR (0x1F1000..0x1F8FFF) and is seeded from Page 62 once on first boot.
 *   0x0800FC00 - 0x0800FFFF : 1KB internal Flash Page 63 reserved for config (cfg_save/cfg_load)
 * 16KB SRAM:
 *   0x20000000 - 0x20003FFF : .data, .bss, then the main stack growing down from _estack
 */
ENTRY(Reset_Handler)

MEMORY
{
    FLASH (rx)  : ORIGIN = 0x08001000, LENGTH = 58K
    RAM   (rwx) : ORIGIN = 0x20000000, LENGTH = 16K
}

_estack = ORIGIN(RAM) + LENGTH(RAM);

/* Minimum RAM that must stay free between the end of .bss and _estack for the main stack (+ USART1 ISR frame).
 * Static call-graph analysis (build.ps1, -fcallgraph-info=su) measured 1.9-2.3 KB worst case on v3.0 and the
 * v4.0 work-in-progress modules (deepest chain: boot-time Page 62 -> NOR migration, ~1 KB local buffer), so 3 KB
 * keeps a margin. build.ps1 checks the exact worst case against the real free RAM on every build; this ASSERT
 * is the coarse, always-on guard. */
_Min_Stack_Size = 0xC00;

SECTIONS
{
    .isr_vector :
    {
        . = ALIGN(4);
        KEEP(*(.isr_vector))
        . = ALIGN(4);
    } > FLASH

    .text :
    {
        . = ALIGN(4);
        *(.text*)
        *(.rodata*)
        /* ARM/Thumb interworking and erratum veneers + IFUNC PLT: always empty on Cortex-M, listed only so the
         * linker does not place them as orphans. */
        *(.glue_7) *(.glue_7t) *(.vfp11_veneer) *(.v4_bx) *(.iplt)
        /* Constructor/destructor tables: startup.c never runs them, so they must stay empty (ASSERT below). */
        . = ALIGN(4);
        __ctors_start = .;
        KEEP(*(.preinit_array*)) KEEP(*(.init_array*)) KEEP(*(.fini_array*)) KEEP(*(.ctors*)) KEEP(*(.dtors*))
        __ctors_end = .;
        . = ALIGN(4);
        _etext = .;
    } > FLASH

    /* IFUNC relocations: must stay empty (no dynamic loader). */
    .rel.dyn :
    {
        *(.rel.iplt)
    } > FLASH

    /* .data is copied word-by-word by Reset_Handler from _sidata to _sdata.._edata: both the run address and the
     * load address must be 4-byte aligned, so the alignment is on the output section itself (the load address
     * follows the section alignment) instead of only inside it. */
    _sidata = LOADADDR(.data);
    .data : ALIGN(4)
    {
        _sdata = .;
        *(.data*)
        *(.igot.plt)
        . = ALIGN(4);
        _edata = .;
    } > RAM AT > FLASH

    .bss (NOLOAD) : ALIGN(4)
    {
        _sbss = .;
        *(.bss*)
        *(COMMON)
        . = ALIGN(4);
        _ebss = .;
    } > RAM

    .ARM.attributes 0 : { KEEP(*(.ARM.attributes)) }

    /DISCARD/ :
    {
        *(.ARM.exidx*)
        *(.ARM.extab*)
        *(.comment*)
    }
}

/* Free compile-time guards (no code, no bytes). */
ASSERT(ADDR(.isr_vector) == ORIGIN(FLASH), "Vector table must be the first thing at 0x08001000 (bootloader jumps there, SCB->VTOR = 0x08001000)")
ASSERT(SIZEOF(.isr_vector) >= (16 + 28) * 4 && SIZEOF(.isr_vector) <= (16 + 37) * 4, "Vector table must cover at least IRQ27 (USART1) and at most the 37 AT32F421 IRQs")
ASSERT(__ctors_end == __ctors_start, "Constructors/destructors (.init_array etc.) are not supported: startup.c does not run them")
ASSERT(SIZEOF(.rel.dyn) == 0, "IFUNC relocations are not supported on bare metal")
ASSERT(_sidata % 4 == 0 && _sdata % 4 == 0 && _edata % 4 == 0, ".data must be word aligned (copied word-by-word)")
ASSERT(_sbss % 4 == 0 && _ebss % 4 == 0, ".bss must be word aligned (zeroed word-by-word)")
ASSERT(_sidata + (_edata - _sdata) <= ORIGIN(FLASH) + LENGTH(FLASH), "Application image overflows 0x0800F800 (Page 62)")
ASSERT(_ebss + _Min_Stack_Size <= _estack, "RAM overflow: .data + .bss leave less than _Min_Stack_Size bytes for the stack")
