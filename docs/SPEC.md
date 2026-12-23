# Player specification

Hardware, safety rules, video file format, upload protocol and playback of the player firmware v2.1.
([Documentation index](README.md))

The player is a separate firmware. It shares nothing at run time with CYBER-5RH, but its low-level files (`startup.c`,
`hal.c`, `lcd.c`, `bk4819.c`, `at32f421.h`, `linker.ld`) are trimmed copies from CYBER-5RH v4.6.

## Hardware used

| Part | Facts |
|---|---|
| Processor | AT32F421C8T7, Cortex-M4 at 120 MHz, 64 KB flash, 16 KB RAM. The application starts at 0x08001000 (at most 59,392 B); the bootloader below it is never touched |
| Screen | ST7735, 160x128, RGB565, on SPI2 at 15 MHz. 30 MHz gave a white screen on the author's radio |
| Storage | XMC 25QH16C, 2 MB SPI NOR flash, on SPI1 at 15 MHz |
| Sound | Tone generators of the BK4819 radio chip on a bit-banged 3-wire bus. There is no DAC. PB7 switches the speaker amplifier. Only Tone1 (REG_71) is heard on the speaker; Tone2 (REG_72) is not |
| LEDs | PA13 red, PA14 green |
| Cable | USART1, 115200 baud 8N1, PA9 TX, PA10 RX (shared with PTT, which the player ignores) |
| Power | PB0 senses the knob, PF6 holds the power on |

## Safety rules

- **No transmission.** The transmitter is never keyed, and the power amplifier is switched off at start (REG_36 = 0x007F).
- **Writes to the NOR flash only inside 0x010000 <= address < 0x1F0000**, enforced in the one module that can write
  (`nors.c`). Below is the factory settings area and the factory calibration (0xF000), above are the CYBER-5RH channels and
  settings.
- The internal flash is never written.
- The power knob works at all times. The player polls it and releases the power latch after 50 ms.
- The flashlight (PF7) is never switched on.

## Video file

`badapple.img` is written to the NOR flash at 0x010000. The largest size is 1,966,080 B. All numbers are little-endian.

### Header, 64 bytes

| Offset | Type | Field |
|---|---|---|
| 0 | u32 | Magic 0x4C504142 ("BAPL") |
| 4 | u16 | Version = 3 |
| 6 | u16 | Header size = 64 |
| 8 | u16 | Width, a multiple of 8, at most 160 |
| 10 | u16 | Height, at most 128 |
| 12 | u16 | fps_num |
| 14 | u16 | fps_den (frame period = fps_den / fps_num seconds) |
| 16 | u32 | Number of frames |
| 20 | u32 | Video offset (from the start of the file, as all offsets) |
| 24 | u32 | Video length |
| 28 | u32 | Audio offset |
| 32 | u32 | Audio length (16-byte audio header + data) |
| 36 | u32 | Total length, header included |
| 40 | u32 | CRC-32 of bytes 64 to the end |
| 44 | u32 | LED offset, 0 = none |
| 48 | u32 | LED length, 4 bytes per event |
| 52 | u8[8] | Reserved, 0 |
| 60 | u32 | CRC-32 of bytes 0 to 59 |

CRC-32 is the standard one (reflected, polynomial 0xEDB88320, start and final XOR 0xFFFFFFFF).

Versions 1 and 2 belong to the players v1.x and v2.0. The v2.1 player recognises them and asks for a new file.

### Video section

A BAV1 stream, see [CODEC.md](CODEC.md). The release uses 160x120 at 30 fps, centred on the 160x128 screen.

### Audio section ("BAT3")

A 16-byte header, then 20 bits per tick:

| Offset | Type | Field |
|---|---|---|
| 0 | u32 | Magic 0x33544142 ("BAT3") |
| 4 | u16 | Ticks per second = 2000 |
| 6 | u16 | Flags. Bit 0: interpolate the gain at 4 kHz |
| 8 | u32 | Number of ticks |
| 12 | u32 | Length of the data |

Two ticks are packed in 5 bytes. For each tick `v = word13 | gain7 << 13`, and the 40-bit number is `v0 | v1 << 20`.
The player writes `REG_71 = word13 << 3` (= Hz x 10.32444) and `REG_70 = 0x8000 | gain7 << 8`. Tick 0 falls on the moment
frame 0 is shown. Pitch and gain may change by any amount in every tick; [MUSIC.md](MUSIC.md) explains why.

- **The generator is never switched off while the speaker amplifier is on.** Switching it is a loud click, and gain 0 is not
  silent ([RADIO-SOUND.md](RADIO-SOUND.md)). A rest is "idle": word 312 (30 Hz), gain 1.
- **Gain interpolation** (flag bit 0): tick *k* plays `(3 g[k] + g[k-1] + 2) >> 2` in its first half and
  `(3 g[k] + g[k+1] + 2) >> 2` in its second half, never below 1. This weakens unwanted tones by about 8 dB (median in
  `test/music/check_music.py`).

`badapple.img` has the flag set, `badapple_plain.img` does not. They are otherwise the same.

### LED section

Sorted events of 4 bytes: bits 0 to 23 time in ms, bit 24 red LED, bit 25 green LED. Each event is the complete state.

## Upload protocol

The PC side is `tools/upload.py`, the radio side `fw/src/upload.c`.

**Upload mode** starts when the header in the NOR flash is not valid, or when `MENU` is held while switching on.

Frames from the PC: `0xA5 0x5A | command u8 | length u16 | payload | CRC-16`, the CRC (CCITT-FALSE, little-endian) covering
command to payload. The radio answers with one byte: `0x06` accepted, `0x15` damaged or not possible now (the PC sends the
frame again), `0x18` fatal error.

| Command | Payload | What the radio does |
|---|---|---|
| 0x01 HELLO | none | Accepts, then sends the line `BAPL1 <largest size>\n` |
| 0x02 BEGIN | u32 total length | Checks the size |
| 0x03 DATA | u32 offset + up to 4096 bytes | Erases, writes and reads back. Offsets are sequential multiples of 4096 |
| 0x04 END | none | Checks the header and the whole content, accepts, then plays |

The 64-byte header is kept in RAM and written last, after END has read the whole file back and both CRCs match. An
interrupted upload therefore leaves no valid header, and the radio starts in upload mode again. This is also why the start
needs to check only the header.

## Playback

1. Start: clock, screen, radio chip in receive idle with the sound muted, header check, title card for 2.5 s (any key skips it).
2. Frame *k* is due at *k* x fps_den / fps_num seconds. A late frame is decoded but not drawn, so picture and sound stay
   together.
3. Only changed runs of 8-pixel groups are sent to the screen.
4. The timer interrupt runs every 250 us and is the only code that talks to the radio chip while music plays. It writes the
   values prepared in the previous call first, so they always reach the chip at the same delay. The main loop copies the
   stream from the NOR flash into a 2 KB ring buffer (409 ms).
5. If the buffer ever ran empty, the sound would fade to idle without a click and continue at the right place.
6. At the end the last frame stays for 2 s, then the video starts again. `EXIT` starts again at once.
