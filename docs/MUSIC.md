# Music and lights

How one beep generator plays a whole band, how the arrangement is made from a MIDI file, and how the LEDs follow it.
([Documentation index](README.md))

## The problem

The BK4819 radio chip has two tone generators. Each one makes a single sine wave with a chosen pitch and volume. On this radio
only the first (Tone1) reaches the speaker, and there is no way to play sound samples. So the player has exactly one voice:
one pitch and one volume at a time.

## One tone, many instruments

A sum of sine waves can always be written as **one** sine wave whose volume and phase change over time. For partials with
amplitude A and phase θ:

```
Z(t) = sum of A_i(t) * exp(j * θ_i(t))        volume = |Z(t)|        phase = arg Z(t)
```

`tools/polysynth.py` adds up all notes and drums as a complex signal Z and then writes, 2,000 times a second, the volume |Z| and
the pitch that makes the phase advance like Z. The generator keeps its phase when the pitch changes, so what comes out is the
whole sum: the parts really sound at the same time, they do not take turns.

What limits it:

- **2,000 steps per second.** Everything that sounds at one moment must lie within about ±700 Hz of a common centre. A partial
  at distance *d* from the centre gets an unwanted mirror tone 2,000 Hz away, about `20 log10(d / (2000 - d))` dB weaker: -20 dB at
  180 Hz, -12 dB at 400 Hz. The arranger limits partials whose mirror tone would be heard, and the player can interpolate the
  volume at 4 kHz, which weakens the mirror tones further.
- **7 bits of volume** shared by all parts. A look-ahead limiter pulls the mix down where the sum would exceed the ceiling
  (0.64 % of the time in this song).
- **Volume 0 is not silent**, and switching the generator off clicks. The generator therefore runs all the time, and a rest is a
  30 Hz tone at volume 1, which this speaker cannot reproduce. See [RADIO-SOUND.md](RADIO-SOUND.md).

## The arrangement

`tools/arrange.py` writes the music, using the plan in `tools/score.py`.

| Part | Where the notes come from |
|---|---|
| Melody | MIDI track `Saxophone`, one octave higher, with slides and vibrato |
| Riff | MIDI tracks `Program:ElectricGuitar` and `Piano` |
| Harmony riff, chord roots | MIDI track `Horn` |
| Bass | Built from the roots of the riff. The intro has its own simple bass pattern in the script |
| Chords | Built from the chord roots, placed between the riff notes |
| Drums, fills, echoes | Patterns in the scripts |

The scripts contain no copy of the melody or the riff. Without the MIDI file there is no song. The plan does contain the length of
each section, the places of the drum fills, chord names and the intro's bass pattern, so **it fits only the MIDI file it
was written for** ([VIDEO-FILE.md](VIDEO-FILE.md)).

Each part has a level "as heard" relative to the melody, in the table `MIX`. The script converts it with the measured response of
the radio's speaker. Low notes are played through their 2nd to 6th partial, because the speaker is weak below 400 Hz; the ear
adds the missing fundamental. Partials of the same pitch share one phase, so doubled notes add up instead of cancelling.

## Alignment

The MIDI file and the video do not run at the same speed. `tools/midi_align.py` finds the relation from the soundtrack:

1. **Coarse:** harmony (12-bin chroma) of the soundtrack against the notes, over speed ±5 % and offset ±30 s. Note onsets alone are
   not enough, because the riff repeats all the time.
2. **Fine:** onsets of the soundtrack against onsets of the notes, over ±0.6 s.
3. **Piecewise:** the remaining delay in 20-second windows gives small corrections (at most 25 ms).

With the files used for the release: offset 1,365 ms, speed 0.9928.

## The lights

`tools/leds.py` makes the LED events from the same score. Red is the kick, green the clap, both together (orange) a hit. In the
choruses each beat starts orange and then turns green if the melody went up or red if it went down.

The beat gives 2.3 flashes per second. Fills, the end of the build-up and some chorus pickups are faster (up to 8 in one second),
each for less than a second.

## Use the synthesizer for something else

`polysynth.py` does not depend on this song. A minimal example that makes a playable audio section:

```python
import sys
sys.path.insert(0, "tools")
import numpy as np
import polysynth as P

m = P.Mixer(3000)                                       # 3 seconds
env = np.interp(np.arange(4000), [0, 10, 3900, 3999], [0, 1, 0.6, 0])      # 2 s at 2000 values per second
for hz, level in ((622.3, 40), (740.0, 28), (932.3, 20)):
    m.partial(200, hz, level * env)                     # start in ms, pitch, loudness curve
stream = m.finish()
assert not P.check3(stream)
open("build/music.bats3", "wb").write(P.pack3(stream, interp=True))
```

`P.render3(stream)` returns the sound of the chip as a 48 kHz waveform and `P.radio(x)` what the radio's speaker makes of it.
