# Making the video file yourself

How to make `badapple.img` from your own copies of the video and the MIDI file. ([Documentation index](README.md))

The ready-made file is on the [Releases page](https://github.com/Remus322/uv5rh-bad-apple/releases/latest). This page is for
those who want to make it, or change it.

## What you need

- Python 3 with `numpy` (`pip install numpy`), and [ffmpeg](https://ffmpeg.org/) with `ffprobe`. They must be on the PATH, or set
  the environment variable `FFMPEG` to the full path of `ffmpeg.exe`; `ffprobe` is then looked up beside it.
- **The video**: your own copy of the Bad Apple!! shadow-art video, with its soundtrack. The soundtrack is only used to find the
  timing.
- **The MIDI file**: the "Octet" arrangement credited to Kino Geno, distributed as
  `Touhou - Bad Apple!! - Octet - Kino Geno.mid`. Another MIDI file will not work: the scripts look for its track names and are
  written for its bars.

This repository contains neither file and cannot tell you where to get them. The release was made with:

| File | SHA-256 |
|---|---|
| Video, 960x720, 60 fps, 219.5 s | `53662d2cc9b9f43af271ae900f57fd7ef2183699e9b4ebd5d91bf13d6dd2df67` |
| MIDI file, 45,509 B | `a4ca25c57ad5cb24228208ad9ad069641e8d91653fa6ac92b59019d8d4d6b1bf` |

With exactly these two files the result is byte for byte the released `badapple.img` (checked with ffmpeg 9.0.2). Another copy
of the video, for example with another resolution or frame rate, gives a slightly different picture, and the timing is
found again from its soundtrack.

## In one step

```powershell
python tools\make_image.py --video "C:\path\to\video.mp4" --midi "C:\path\to\octet.mid" --out badapple.img
```

This takes about half a minute. Add `--preview preview.mp4` to see what the screen will show, or `--plain` for the version with
less work for the radio (`badapple_plain.img`).

Check and send it:

```powershell
python tools\upload.py COM5 badapple.img
```

`upload.py` checks the file completely before it opens the port.

## Step by step

```powershell
$v = "C:\path\to\video.mp4"; $m = "C:\path\to\octet.mid"
python tools\arrange.py --video $v --midi $m --wav build\music.wav     # -> build\music.bats3, and a WAV to listen to
python tools\leds.py    --video $v --midi $m                           # -> build\leds.bin
python tools\encode.py  --video $v --bats3 build\music.bats3 --leds build\leds.bin --out badapple.img
```

The first script finds the timing and stores it in `build\align_cache.json`; it is found again if you change one of the files.

Useful variations:

- **Only the music or the lights changed:** `tools\replace_audio.py` keeps the picture and takes a second:

  ```powershell
  python tools\replace_audio.py --img badapple.img --bats3 build\music.bats3 --leds build\leds.bin --out new.img
  ```
- **Another mix:** change the levels in the table `MIX` in `tools\arrange.py`.
- **Your own music:** write a stream with `tools\polysynth.py`, see [MUSIC.md](MUSIC.md#use-the-synthesizer-for-something-else).
- **Another video:** `encode.py` takes any video. Black and white pictures with large areas work best. If the file gets too big it
  tries 24, 20 and 15 fps. Without music and lights: `--silent --no-leds`.
- **Listen and watch together:** `encode.py --preview preview.mp4`, then
  `python tools\leds_preview.py preview.mp4 build\music.wav`.

The files you make contain other people's work. Do not add them to this repository; `.gitignore` blocks the usual types.
