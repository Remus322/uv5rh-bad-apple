# Documentation

Technical documentation of the Bad Apple!! player for the Baofeng UV-5RH. For an overview and how to play it, see the
[main README](../README.md).

| Document | What it covers |
|---|---|
| [SPEC.md](SPEC.md) | The player: hardware, safety rules, video file format, upload protocol, playback |
| [CODEC.md](CODEC.md) | BAV1, the 1-bit video codec: bitstream, contexts, decoder cost |
| [MUSIC.md](MUSIC.md) | The music engine: several instruments from one tone generator, the arrangement, the LEDs |
| [RADIO-SOUND.md](RADIO-SOUND.md) | What the real radio does to the sound, measured from a recording |
| [VIDEO-FILE.md](VIDEO-FILE.md) | Making `badapple.img` from your own copies of the video and the MIDI file |
| [BUILDING.md](BUILDING.md) | Building the firmware |
| [TESTING.md](TESTING.md) | The tests and how to run them |

## Source tree

| Folder | Contents |
|---|---|
| `fw/` | Firmware in C, build script, linker script |
| `tools/` | Python: video encoder, music, LEDs, uploader |
| `test/` | Emulator, codec and music tests |
| `docs/` | This documentation |
