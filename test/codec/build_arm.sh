#!/bin/sh
# Build fw/src/vdec.c for the Cortex-M4 with the firmware's compiler flags: object size + Unicorn harness ELF.
cd "$(dirname "$0")"
TC="${ARM_GCC_BIN:-/c/Program Files (x86)/Arm GNU Toolchain arm-none-eabi/14.2 rel1/bin}"     # folder of arm-none-eabi-gcc
FL="-mcpu=cortex-m4 -mthumb -Os -ffreestanding -fno-builtin -Wall -Wextra -Werror -nostdlib -fno-function-sections -fno-data-sections -fno-tree-forwprop -fno-reorder-blocks -fno-schedule-insns2 -fno-tree-dominator-opts -fno-ipa-sra -fno-if-conversion -fno-tree-tail-merge -fno-optimize-sibling-calls -fno-move-loop-invariants -fno-caller-saves -fno-shrink-wrap -mtune=cortex-m0 -fno-tree-loop-ivcanon --param=max-inline-insns-single=10 -fno-tree-bit-ccp --param=max-inline-insns-auto=5 -fno-tree-phiprop -fno-ipa-modref"
mkdir -p out
"$TC/arm-none-eabi-gcc" $FL -c ../../fw/src/vdec.c -o out/vdec_arm.o || exit 1
"$TC/arm-none-eabi-size" -A out/vdec_arm.o | grep -E "^\.(text|rodata|bss|data)"
"$TC/arm-none-eabi-gcc" $FL -flto -T arm.ld arm_harness.c ../../fw/src/vdec.c -lgcc -o out/vdec_arm.elf || exit 1
"$TC/arm-none-eabi-nm" -S --size-sort out/vdec_arm.elf | grep -iE " (t|r|b) " | tail -8
"$TC/arm-none-eabi-objdump" -d out/vdec_arm.elf > out/vdec_arm.dis
