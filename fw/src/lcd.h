#ifndef BA_LCD_H
#define BA_LCD_H

#include <stdint.h>
#include <stdbool.h>

#define LCD_W 160
#define LCD_H 128

#define RGB565(r,g,b) ((uint16_t)((((r) & 0xF8U) << 8) | (((g) & 0xFCU) << 3) | ((b) >> 3)))

#define COL_BLACK  0x0000U
#define COL_WHITE  0xFFFFU
#define COL_GRAY   RGB565(120, 120, 120)
#define COL_DARK   RGB565(40, 40, 40)
#define COL_RED    RGB565(255, 48, 48)
#define COL_GREEN  RGB565(64, 255, 120)
#define COL_AMBER  RGB565(255, 184, 0)

void lcd_init(void);
void lcd_set_window(uint16_t x0, uint16_t y0, uint16_t x1, uint16_t y1);
void lcd_begin_pixels(uint16_t x0, uint16_t y0, uint16_t x1, uint16_t y1); /* window + RAMWR, CS low, DC data */
void lcd_end_pixels(void);
void lcd_fill_rect(int x, int y, int w, int h, uint16_t color);
void lcd_clear(uint16_t color);
void lcd_str_scale(int x, int y, const char *s, uint16_t fg, uint16_t bg, uint8_t scale); /* 6x8 cells x scale */
void lcd_str_center(int y, const char *s, uint16_t fg, uint16_t bg, uint8_t scale);

#endif /* BA_LCD_H */
