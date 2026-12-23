/* Host stub of fw/src/nors.h for the codec tests: nors_* read from an in-memory NOR image. */
#ifndef NORS_H
#define NORS_H
#include <stdint.h>
#include <stdbool.h>
void    nors_open(uint32_t addr);
uint8_t nors_byte(void);
extern const uint8_t *stub_nor;     /* image mapped at NOR address stub_base */
extern uint32_t stub_base, stub_len, stub_reads;
#endif
