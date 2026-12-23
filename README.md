<div align="center">

# Bad Apple!! on a Baofeng UV-5RH

**The whole shadow-art video, 160x120 at 30 frames per second, with music, on a cheap handheld radio.**

[![Release](https://img.shields.io/github/v/release/Remus322/uv5rh-bad-apple?label=download&color=00b8d4)](https://github.com/Remus322/uv5rh-bad-apple/releases/latest)
[![Code: GPL-3.0](https://img.shields.io/badge/code-GPL--3.0-ff0080)](LICENSE)
![Written in C and Python](https://img.shields.io/badge/written%20in-C%20and%20Python-00c853)
![Made with AI](https://img.shields.io/badge/made%20with-AI-ffab00)

[**Download**](https://github.com/Remus322/uv5rh-bad-apple/releases/latest) ·
[**Play it**](#play-it) ·
[**How it works**](#how-it-works) ·
[**Technical documentation**](docs/README.md)

<img src="docs/images/screens.png" alt="The upload screen and the title card of the player" width="620">

</div>

## What is this?

A small stand-alone firmware for the Baofeng UV-5RH. You flash it instead of the normal firmware, send it the video over
the programming cable once, and from then on the radio plays Bad Apple!! every time you switch it on: 3 minutes and 39
seconds of video, a chiptune band, and the red and green LED flashing on the beat.

It does nothing else. It is not a radio while it is installed: it **never transmits**, and you go back to normal by
flashing another firmware.

It is the side project of [CYBER-5RH](https://github.com/Remus322/CYBER-5RH), a full custom firmware for the same radio.

> **Flashing lights.** The video has fast black and white changes and the LED blinks with the drums, for short moments up
> to eight times a second. Do not use it if you are sensitive to that.

## Play it

**You need:** a UV-5RH with the **BK4819** board
([which radios fit](https://github.com/Remus322/CYBER-5RH/blob/main/docs/installation.md#which-radios-fit)), the USB
programming cable, a Windows PC, [Python](https://www.python.org/downloads/), and a firmware file to go back to.

1. From the [latest release](https://github.com/Remus322/uv5rh-bad-apple/releases/latest), download `BADAPPLE_BK.BF` (the
   player) and `badapple.img` (the video file). Also download this repository (green **Code** button, *Download ZIP*).
2. Flash `BADAPPLE_BK.BF` with BF Radio Flasher, exactly
   [as described for CYBER-5RH](https://github.com/Remus322/CYBER-5RH/blob/main/docs/installation.md#flash-the-radio).
3. Switch the radio on. It says **WAITING FOR VIDEO**.
4. Leave the cable plugged in and send the video, with your own COM port instead of `COM5`. It takes about 2.5 minutes:

   ```powershell
   pip install pyserial
   python tools\upload.py COM5 badapple.img
   ```
5. **Unplug the cable.** While it is in the jack, the sound goes to the cable instead of the speaker. Turn up the volume.

| Key | What it does |
|---|---|
| `EXIT` | Start again from the beginning |
| Power knob | Off, at any time |
| `MENU` held while switching on | Upload screen, to send another file |

The video repeats by itself. The player and the video file belong together: v2.1 needs a v2.1 file.

You can also [make the video file yourself](docs/VIDEO-FILE.md) from your own copy of the video.

### Going back to a normal radio

Flash a normal firmware in the same way: [CYBER-5RH](https://github.com/Remus322/CYBER-5RH/releases/latest) or your
factory file. The bootloader is never touched, so this always works.

- **The factory calibration, the factory settings area and your CYBER-5RH channels and settings are not written.**
- The video overwrites the middle of the radio's memory chip (0x010000 to 0x1EFFFF). CYBER-5RH does not need that area. What
  the factory firmware keeps there is not known, and going back to the factory firmware after an upload has not been checked.

### If something is wrong

| What you see or hear | Try |
|---|---|
| No sound | Unplug the cable and turn the volume knob up |
| A faint whine, roughness, or the picture stutters | Send `badapple_plain.img` from the release instead. No reflash needed |
| `upload.py` gets no answer | Check the COM port, push the plug in fully, close other programs that use the port. `python tools\upload.py COM5 --probe` tests the connection |
| The upload stopped half way | Run it again. The radio never plays an incomplete file |
| **OLD VIDEO: SEND V2.1 FILE** | The radio still holds a file for an older player. Send the current one |

## How it works

```mermaid
flowchart LR
    V["Video<br>960x720, 60 fps"] --> E["encode.py<br>160x120, 1 bit, 30 fps<br>own codec"]
    M["Notes<br>MIDI file"] --> A["arrange.py<br>polysynth.py<br>2000 tone steps per second"]
    M --> L["leds.py<br>light show"]
    E --> I["badapple.img<br>1.5 MB"]
    A --> I
    L --> I
    I -- "upload.py<br>programming cable" --> N["Radio<br>2 MB memory chip"]
    N --> S["Screen"]
    N --> T["Tone generator<br>and speaker"]
    N --> D["Red / green LED"]
```

The radio has a 120 MHz processor, 16 KB of working memory and 2 MB of storage. Three things make it fit:

- **The picture.** Every pixel is black or white, so a purpose-built codec predicts each pixel from its neighbours and from
  the previous frame. The 6,584 frames shrink from 15.8 MB to 417 KB. Only the parts of the screen that changed are redrawn.
- **The music.** The radio cannot play recordings. Its radio chip can only make beeps, and just one of its two tone
  generators reaches the speaker. The player changes the pitch and the volume of that single tone 2,000 times a second,
  calculated so that the result sounds like melody, riff, bass, chords and drums at the same time.
- **The timing.** A timer interrupt plays the music at an exact rhythm, and the picture follows the same clock.

The details are in the [technical documentation](docs/README.md).

## Status

Version 2.0 has played on the author's real UV-5RH, and a phone recording of it showed how the speaker really behaves.
Version 2.1 was rebuilt around those measurements. It plays the whole song in the emulator without losing a frame or a note;
a run of v2.1 on a real radio has not been recorded yet. Reports are welcome in the
[issues](https://github.com/Remus322/uv5rh-bad-apple/issues).

## How it was made

This project was made entirely with AI. Claude (Anthropic), working in Claude Code, wrote the firmware, the codec, the
synthesizer, the musical arrangement, the tests and this documentation. **Remus322** had the idea, directed the work, and
listened and tested on the real radio.

## Credits

This is an **unofficial fan project**. It is not connected to or endorsed by the people below, or by Baofeng.

- **Original music:** ZUN (Team Shanghai Alice), "Bad Apple!!" from the Touhou Project game *Lotus Land Story* (1998)
- **Arrangement:** "Bad Apple!! feat. nomico" by Alstroemeria Records. Arrangement by Masayoshi Minoshima, vocals by nomico,
  lyrics by Haruka
- **Shadow-art video:** Anira, based on a storyboard by Μμ
- **MIDI file used for the notes:** "Octet", credited to Kino Geno in its file name
- **This project:** [Remus322](https://github.com/Remus322) and lots of AI
- **Hardware groundwork:** [CYBER-5RH](https://github.com/Remus322/CYBER-5RH) and the projects it credits

### Rights

- **The music and the video are not in the public domain.** Their rights stay with their creators.
- The original video, song and MIDI file are not in this repository and not in its releases.
- `badapple.img` on the Releases page is a converted fan-work file: a 160x120 black-and-white version of the picture and a
  new chiptune arrangement for the radio's tone generator, made from the works credited above.
- The [GPL-3.0 licence](LICENSE) covers **the code and documentation only**. It does not cover `badapple.img`, and it gives
  you no rights to the music or the video.
- If you hold rights in one of these works and want the file removed, please
  [open an issue](https://github.com/Remus322/uv5rh-bad-apple/issues).
