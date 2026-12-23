# BAV1, the 1-bit video codec

The format of the video section, how the encoder prepares the picture, and what decoding costs.
([Documentation index](README.md))

BAV1 is a small codec written for this project (it has nothing to do with AV1). Encoder and Python reference decoder:
`tools/vcodec.py`. File builder: `tools/encode.py`. C decoder: `fw/src/vdec.c`.

## Result on the real video

| | |
|---|---|
| Source | 960x720 at 60 fps, 219.5 s |
| Output | 160x120 at 30 fps, 6,584 frames |
| Video stream | 417,196 B (63 B per frame on average, largest frame about 366 B), 21 % of the available memory |
| Decoding | On average 166,000 instructions per frame, 441,000 in the worst frame. Assuming 1.5 cycles per instruction that is 2.1 ms and 5.5 ms of the 33 ms a frame lasts |
| Static RAM | About 2.6 KB, plus the frame itself (2,400 B) |

## Pipeline (encode.py)
1. ffmpeg decodes the first real video stream (`-map 0:V:0`, attached cover art ignored), scales with area averaging
   into `--size` keeping the aspect (letterbox black), converts to 8-bit gray.
2. Frame-rate conversion by box averaging: output frame k = mean of the source frames whose index is in
   `[round(k*S/D), round((k+1)*S/D))`; 60 -> 30 fps = mean of each pair (a moving edge lands at its mid position).
3. Threshold (default 128, 1 = white) with temporal hysteresis (default +-16): a pixel whose gray value lies within the
   band keeps its previous value. This removes edge flicker from compression noise (changed pixels that revert next
   frame: 7.5 % -> 5.8 %) and saves 2.7 % of the stream. `--hysteresis 0` disables it.
4. BAV1 encoding (below), then the file header and CRCs ([SPEC.md](SPEC.md)), size check (refuses images larger than the window).

## Bitstream
`video` section = `"BV" 0x01 0x00` + one binary range-coded bitstream for the whole video (no per-frame alignment,
sequential decode only).

### Range coder (LZMA style)
- Decoder state `range` (init 0xFFFFFFFF), `code` (init: first 5 bytes big-endian; the first is always 0).
- Probabilities: u16 `p` = P(bit = 0) * 65536, all initialised to 32768.
- Decode one bit with probability slot `p`: `while range < 2^24: range <<= 8, code = code << 8 | next byte`;
  `bound = (range >> 16) * p`; if `code < bound`: bit 0, `range = bound`, `p += (65536 - p) >> 5`;
  else bit 1, `code -= bound`, `range -= bound`, `p -= p >> 5`.
- Encoder: LZMA `ShiftLow` with carry propagation, flushed with 5 `ShiftLow`.

### Probability slots (1,035)
| slot | use |
|---|---|
| 0..1023 | pixels, 10-bit context |
| 1024 EOS | per frame: 1 = end of stream |
| 1025 SKIP | 1 = frame identical to the previous one |
| 1026 INV | 1 = invert the whole previous frame before coding this one (scene flips) |
| 1027..1034 TILE | tile CHANGED flag, context = left + 2*above + 4*same tile in previous frame |

### Frame
```
EOS bit (1 -> stop)            SKIP bit (1 -> no change; all tile-history flags := 0; next frame)
INV bit (1 -> fb ^= 0xFF everywhere, every row reported changed)
for band in 0 .. ceil(h/8)-1 (rows 8*band .. 8*band+7):
    for tx in 0 .. w/8-1: CHANGED[tx] with context left = CHANGED[tx-1] of this band (0 at tx = 0),
                          above = CHANGED[tx] of the band above in this frame (0 for band 0),
                          prev  = CHANGED[tx] of this band in the previous frame (0 after a SKIP frame / at start)
    for each row of the band, for x in raster order over the changed tiles: pixel bit with its context
```
Pixels of unchanged tiles keep their previous value. Frame 0 is coded against an all-black previous frame.

### Pixel context (N = frame being decoded, O = previous frame after INV; outside the frame = 0)
| ctx bit | pixel | | ctx bit | pixel |
|---|---|---|---|---|
| 0 | N(x-1, y) | | 5 | N(x, y-1) |
| 1 | N(x-2, y) | | 6 | O(x-1, y) |
| 2 | O(x+1, y) | | 7 | N(x-1, y-1) |
| 3 | N(x+1, y-1) | | 8 | O(x, y+1) |
| 4 | O(x, y) | | 9 | O(x, y-1) |

Bits 2..7 are (N row above, O same row) pairs at x+1, x, x-1: the C decoder bit-interleaves those two rows once per
row (256-entry table) so the 6 bits are one shift + mask per pixel.

The template was chosen on the real video by measuring the conditional entropy of ~20 candidates (6..11 bits):
6 bits 482 KB, 8 bits 459 KB, 9 bits 450 KB, this 10-bit set 433 KB, best 11-bit sets 422 KB (+2 KB RAM, not worth it).
Tiles: 8x4 would save ~5 % but doubles flag work; 16x8 costs +3 %. Adaptation shift 5 beats 4 and 6 (432/434 KB).
JBIG-style context coding with the previous frame in the context is what makes this small: the 1-bit video
is 15.8 MB raw at 30 fps.

### row_changed / spans
`row_changed[y]` = 1 iff row y differs from the previous frame (exact, compared byte-wise over the changed tiles);
INV frames report every row. `vdec_row_span(y, &x0, &x1)` (extension, optional) gives the changed byte range
[x0, x1) of such a row (pixels 8*x0 .. 8*x1-1); full width on INV frames.

## C decoder (fw/src/vdec.c)
- `vdec_init()` reads the 4-byte magic and the 5 range-coder bytes; the first `vdec_next()` clears fb to black.
  Calling `vdec_init()` again restarts from frame 0 (EXIT key, loop at the end).
- In-place decode: five padded line buffers keep new row y-1, old rows y-1, y, y+1 and the row being decoded; bands
  with no changed tile are skipped entirely (no per-row work), so a typical frame costs ~3k coded pixels.
- Byte reads go through `nors_byte()`; at most `len` bytes are read (overrun -> `vdec_next()` returns false).
  Corrupt input can only produce wrong pixels, never out-of-bounds accesses (all indices are bounded by w/h).
- Hot loop: 8 pixels unrolled per byte, ~22 instructions per coded pixel (7 context, 13 coder incl. IT block,
  2 renormalisation test) + ~30 per byte. Compiled with `optimize("O2", "no-tree-loop-distribute-patterns")` on
  `dec_run()` and `vdec_next()` so the firmware's `-Os -mtune=cortex-m0` size flags do not slow it down (and no
  memset/memcpy calls are synthesised).
- NOR read time is extra: a frame needs 63 B on average and about 370 B at most (~0.2 ms at 15 MHz SPI).

## Options of encode.py

`--fps auto|30|24|...`, `--size 160x120`, `--threshold 128`, `--hysteresis 16`, `--start S --duration S` (parts, for tests),
`--stats frames.csv`, `--preview x.mp4|x.gif` (what the screen shows, decoded by the reference decoder; the sound is that of
the source video). `--silent` and `--no-leds` build a file without music or lights. See [VIDEO-FILE.md](VIDEO-FILE.md).

## Tests

See [TESTING.md](TESTING.md#codec).
