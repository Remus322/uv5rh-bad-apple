# Testing

The tests of the player, the codec and the music, and how to run them. ([Documentation index](README.md))

Install the packages with `pip install -r requirements.txt`. Only the tests marked below need your own video, MIDI or image file.

## Player, in the emulator

The firmware runs unchanged on an emulated board: processor, screen, memory chip, keys, serial port, and a log of every value
written to the radio chip. The emulator belongs to [CYBER-5RH](https://github.com/Remus322/CYBER-5RH) (`tests/emu`). It is
expected in `../CYBER-5RH`, or where the environment variable `CYBER_DIR` says.

```powershell
powershell -ExecutionPolicy Bypass -File fw\build.ps1 -NoPack
powershell -ExecutionPolicy Bypass -File fw\build.ps1 -Stub
python test\run_tests.py --jobs 4
```

| Tests | What they check |
|---|---|
| `play`, `play_interp`, `play_stub`, `sparse` | Every pitch and volume value reaches the chip in the right tick, LEDs on time, frames on time, loop, `EXIT`, power off |
| `latency` | Delay and jitter of the register writes |
| `underrun`, `exit_burst` | The sound fades without a click when data is late or playback stops |
| `menu_boot`, `knob`, `blank`, `bad_header`, `v1_image`, `v2_image`, `bad_bats`, `bad_video` | Upload screen, keys, damaged and old files |
| `upload`, `upload_bad` | `upload.py` against the emulated radio, with damaged frames and lost answers |
| `tools` | The Python tools |
| `real`, `stress`, `stress_interp`, `upload_real` | The real video file. Need `--img badapple.img`, otherwise skipped |

Every run also checks the safety rules: nothing that could transmit, no write outside the video area, the generator never switched
while the speaker is on, no flashlight. The test images are made by the scripts (a moving disc and random tones).

The whole song: `python test\run_tests.py --only real --real-seconds 222 --img badapple.img`

The emulator counts one processor cycle per instruction. The real processor is slower because it waits for its flash;
`--cpi 1.5` makes the emulated one slower too.

## Codec

```powershell
cd test\codec
python gen_synth.py            # makes a synthetic shadow-art clip and stress frames (needs ffmpeg)
python run_tests.py            # C decoder against the Python reference; add the path of your video to test that too
sh build_arm.sh                # Git Bash: ARM build of the decoder
python arm_cycles.py IMAGE.img --verify      # instructions per frame, every frame compared with the reference
```

`run_tests.py` compiles the C decoder for the PC with the Python package `ziglang`. It also feeds damaged streams, which must stop
cleanly.

## Music and lights

These need your video and MIDI file (see [VIDEO-FILE.md](VIDEO-FILE.md)):

```powershell
python test\music\check_music.py --video VIDEO --midi MIDI [--quick] [--plots DIR]
python test\music\test_leds.py --video VIDEO --midi MIDI
python tools\polysynth.py                    # self-test of the synthesizer, needs no files
```

`check_music.py` measures the simulated sound: pitch of all 652 melody notes, loudness of the parts, mirror tones, roughness,
timing. `test_leds.py` checks the grid, the length of the flashes and the flash rate.

## Results for v2.1

All 22 player tests, the codec tests and the music and LED tests pass with the released files. In the emulator, at one cycle per
instruction:

- The whole song: 441,280 ticks and 1,337 LED events played exactly as stored, 6,584 frames, none dropped or late. The tightest
  frame was ready 5.0 ms before it was due.
- A new value reaches the radio chip at a constant delay after the timer, with a jitter of 0.07 us.
- The music buffer never fell below 1,778 of 2,048 bytes.
- Uploading `badapple.img` takes 2 minutes 24 seconds.
- The C decoder and the Python reference give the same picture in every frame of the video.

These are emulator results. Player v2.1 has also played on the author's real UV-5RH, but no measurements were taken there.
