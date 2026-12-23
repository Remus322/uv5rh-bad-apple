# What the radio does to the sound

Measurements of the tone generator and speaker of one real UV-5RH, taken from a phone recording of player v2.0.
([Documentation index](README.md))

All numbers are in [`radio_model.json`](radio_model.json). The recording itself is not published, because it contains the song.

**Method.** The exact waveform sent to the chip is known, so it was fitted to the recording as a linear system, with the clock
difference tracked. The impulse response was cut after about 3 ms to remove the room. This model explains the recording with a
coherence of 0.96.

**Read this with care:** one radio, one phone, one position. Some of the curve may come from the phone or a nearby surface.

## Findings the player is built on

1. **Only Tone1 reaches the speaker.** Players v1.2 and v2.0 put half of the music on Tone2, which was silent.
2. **Switching the generator on or off is a loud click**, whatever the volume was before: 99 % of these events in the recording
   have a burst, typically about as loud as the loudest note. v2.0 did this 441 times in the song. v2.1 never does it while the
   speaker is on.
3. **Volume is not proportional to the gain value.** The amplitude follows about (gain + 18), measured for gains 11 to 64. A gain of
   0 with the generator on still sounds. Part of this may be the phone; the player assumes an offset of 16.
4. Pitch and volume changes come out as sent, at the same time (0 ± 80 us).

## Response of the speaker

| Range | Level relative to 831 Hz |
|---|---|
| Below 300 Hz | More than 17 dB weaker, hardly any data |
| 340 Hz | About -10 dB |
| 620 to 690 Hz | About +5.7 dB, a broad resonance |
| 1,080 Hz | -18 dB, a deep hole |
| 2,700 Hz and 3,800 to 4,200 Hz | About +11 dB |
| Above 5 kHz | Falls steeply |

The usable range is about 340 Hz to 6.5 kHz.

**The hole at 1,080 Hz** is there through the whole recording and already in the first 1.5 ms, so it is not the room. A single
reflection with a path 16 cm longer fits the curve better than a resonance, so it probably comes from the position of the phone or
a nearby surface. The mix therefore corrects it only partly (at most 6 dB).

## Other results

- Third harmonic on held notes: -31 to -52 dB at gains up to 45. No held note was louder than gain 64, and nothing was above 84, so
  the player's music stays at 84 or below.
- No whine at multiples of the update rate (1,000 per second in v2.0).
- The step of 2,000 updates per second in v2.1 has not been measured on a real radio.
