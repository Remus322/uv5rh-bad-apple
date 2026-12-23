# Building the firmware

How to build `BADAPPLE_BK.BF` from source on Windows. ([Documentation index](README.md))

## What you need

- [Arm GNU Toolchain 14.2.Rel1](https://developer.arm.com/downloads/-/arm-gnu-toolchain-downloads) (`arm-none-eabi`), in its default
  folder, on the PATH, or given with `-BinDir`.
- For the last step, packing into a `.BF` file, a checkout of [CYBER-5RH](https://github.com/Remus322/CYBER-5RH). The build uses two
  things from it:
  - `fw/pack_bf.ps1`, the packer.
  - `work/stock_5rh_bk_014_part2.bin`, a 1,540-byte block of Baofeng system data that every `.BF` file must contain. It belongs to
    Baofeng and is in neither repository. Extract it once from any released `.BF` file, in the CYBER-5RH folder:
    `python fw/tools/get_region2.py path\to\BADAPPLE_BK.BF`

## Build

With both repositories side by side:

```
some-folder/
  CYBER-5RH/
  uv5rh-bad-apple/
```

```powershell
powershell -ExecutionPolicy Bypass -File fw\build.ps1
```

This writes `BADAPPLE_BK.BF` to the root of this repository. With GCC 14.2 the result is identical to the released v2.1:

| File | Size | SHA-256 |
|---|---|---|
| `fw/build/badapple.bin` | 12,328 B | `8C85A5326551771E3FD2928302CE17A170980DABCA0A91AC49585D790C1D1D0C` |
| `BADAPPLE_BK.BF` | 13,884 B | `D43B55F126D6A5DA572D199FAA8040D721F9D8461DD213A254CB323B359760B2` |

| Option | Meaning |
|---|---|
| `-NoPack` | Compile and check only. Needs no CYBER-5RH |
| `-CyberDir DIR` | Where CYBER-5RH is, if not next to this repository |
| `-Part2Path FILE` | Where the Baofeng block is, if not in `<CyberDir>\work` |
| `-BinDir DIR` | Folder of `arm-none-eabi-gcc.exe` |
| `-Define NAME=VALUE` | Extra settings, for example `BA_GAIN_SCALE=93U` for a quieter player (128 = normal) or `BA_SOUND_DIAG=1` for a test build that shows the registers of the radio chip and plays test sounds before the video |
| `-OutBf FILE`, `-BuildDir NAME` | Other output places, for variants |
| `-Stub` | Test build with a decoder for uncompressed frames, for the [tests](TESTING.md). Never packed |

The script also checks the compiled code: no endless self-calls, and the worst-case stack fits the free RAM (520 B of 5,644 B).

## Source files

| File in `fw/src` | Task |
|---|---|
| `main.c` | Start, title card, playback loop, screen updates |
| `audio.c` | Music and LED playback from the timer interrupt |
| `vdec.c` | Video decoder ([CODEC.md](CODEC.md)) |
| `nors.c` | NOR flash: reading, and the guarded erase and write functions |
| `image.c` | Checks of the video file header |
| `upload.c` | Upload mode |
| `bk4819.c`, `hal.c`, `lcd.c`, `startup.c` | Drivers and start code, trimmed from CYBER-5RH |
| `vdec_stub.c` | Decoder for uncompressed test frames |
