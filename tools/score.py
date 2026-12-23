#!/usr/bin/env python3
"""What the band plays where: the plan of the song and the parts that arrange.py reads from the user's MIDI file.

The notes of the melody, the riff and the harmony riff come from the MIDI file (class Score). This file only holds the plan:
how each block of bars is played, where the drum fills are, and which chord names the roots in the MIDI file stand for.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import song as T  # noqa: E402

hz = T.hz_of_note

# bar range -> how the band plays.  riff: g = guitar riff (follows the chord roots), m = guitar low notes + piano high notes.
# pad: chords between the riff notes (kind "riff": a harmony riff instead of a bass line).  hats 0..2, kick / clap = level
# factors, beta > 0.35 = a chord tone colours the melody, hold 2 = through short notes too, up = octave on top.
SECTIONS = [
    (0, 4, dict(kind="intro", level=1.0, kick=1.0, clap=1.0, hats=1)),
    (4, 8, dict(kind="intro", level=1.0, kick=1.0, clap=1.0, hats=1, teaser=1)),
    (8, 12, dict(kind="riff", level=1.0, kick=1.0, clap=1.0, hats=1, pad=0)),
    (12, 16, dict(kind="riff", level=1.0, kick=1.0, clap=1.0, hats=2, pad=1)),
    (16, 24, dict(kind="song", riff="g", pad=0, hats=1, kick=0.90, clap=0.80, beta=0.30, level=0.94)),
    (24, 32, dict(kind="song", riff="g", pad="fm", hats=1, kick=0.95, clap=0.95, beta=0.45, level=0.97, hold=1)),
    (32, 40, dict(kind="song", riff="g", pad="fm", hats=1, kick=1.0, clap=1.0, beta=0.50, level=1.0, hold=1)),
    (40, 48, dict(kind="song", riff="m", pad="fm", hats=2, kick=1.0, clap=1.0, beta=0.55, level=1.0, hold=1)),
    (48, 56, dict(kind="song", riff="m", pad="fm", hats=1, kick=1.0, clap=1.0, beta=0.45, level=1.0, hold=1)),
    (56, 64, dict(kind="song", riff="m", pad="fm", hats=2, kick=1.0, clap=1.0, beta=0.55, level=1.0, hold=1, steal=1)),
    (64, 68, dict(kind="riff", level=1.0, kick=1.0, clap=1.0, hats=1, pad=1)),
    (68, 72, dict(kind="riff", level=1.0, kick=1.0, clap=1.0, hats=2, pad=1, up=1)),
    (72, 80, dict(kind="song", riff="g", pad="fm", hats=1, kick=0.95, clap=0.95, beta=0.40, level=0.97, hold=1)),
    (80, 88, dict(kind="song", riff="g", pad="fm", hats=2, kick=1.0, clap=1.0, beta=0.50, level=1.0, hold=1)),
    (88, 96, dict(kind="song", riff="m", pad="fm", hats=2, kick=1.0, clap=1.0, beta=0.55, level=1.0, steal=1, hold=1)),
    (96, 100, dict(kind="break", beta=0.60, level=0.90, hold=2)),
    (100, 104, dict(kind="build", beta=0.55, level=1.0, hold=1)),
    (104, 112, dict(kind="song", riff="m", pad="fm", hats=2, kick=1.0, clap=1.0, beta=0.60, level=1.0, hold=1, steal=1)),
    (112, 120, dict(kind="song", riff="m", pad="fm", hats=2, kick=1.0, clap=1.0, beta=0.65, level=1.0, steal=1,
                    big=1, hold=2)),
    (120, 125, dict(kind="outro")),
]
# drum fills: bar -> kind (trip = the MIDI's quarter-note triplets, small = last beat, big = last two beats)
FILLS = {7: "big", 11: "small", 15: "trip", 23: "small", 31: "big", 39: "small", 47: "trip", 55: "small", 63: "big",
         67: "small", 71: "trip", 79: "small", 87: "big", 95: "big", 111: "big", 115: "small", 119: "end"}

PC = {n: i for i, n in enumerate("C C# D D# E F F# G G# A A# B".split())}
CHORDS = {  # name: (root pitch class, quality, triad, colour tones that may appear in the lead's side partials)
    "D#m": ("D#", "m", "D# F# A#", "C#"), "B": ("B", "M", "B D# F#", "A#"), "C#": ("C#", "M", "C# F G#", "D# A#"),
    "A#": ("A#", "M", "A# D F", "G#"),
    "Em": ("E", "m", "E G B", "D"), "C": ("C", "M", "C E G", "B"), "D": ("D", "M", "D F# A", "E B"),
}


class Score:
    """The MIDI parts by bar and 16th, and the chord of every half bar."""

    def __init__(self, song):
        self.s = song
        self.chords = self.chord_map()

    # ------------------------------------------------------------------ harmony
    def chord_map(self):
        """(bar, half) -> chord name, from the Horn's roots; the parts without a Horn are filled in by ear of the MIDI."""
        name = {3: "D#m", 11: "B", 1: "C#", 2: "A#"}          # Horn D over C#..D in the turnaround = A#/D
        out = {}
        for b in range(0, 126):
            for h in (0, 1):
                out[b, h] = "D#m" if b < 104 else "Em"
        for n in self.s.by_track("Horn"):
            if 64 <= n.bar < 72:
                continue
            t, end = n.bar * 2 + int(n.slot // 8), n.bar * 2 + (n.slot + (n.off - n.on) / 108.7) / 8
            while t < end - 0.3:
                out[t // 2, t % 2] = name[n.pitch % 12]
                t += 1
        for b in range(104, 120):
            out[b, 0] = out[b, 1] = ("C", "D", "Em", "Em")[b % 4]
        out[103, 1] = "D"
        return out

    def chord(self, bar, slot):
        return self.chords[min(bar + int(slot // 16), 125), int(slot % 16 >= 8)]

    def harmony_below(self, pitch, chord):
        """Nearest chord tone 3..9 semitones under the melody note."""
        tri = [PC[x] for x in CHORDS[chord][2].split()]
        for i in range(3, 10):
            if (pitch - i) % 12 in tri:
                return pitch - i
        return pitch - 12

    # ------------------------------------------------------------------ parts
    def t(self, bar, slot=0.0):
        return self.s.ms(bar, round(slot * 24) / 24)           # the MIDI's slots read 2.01, 9.34...: snap to the grid

    def notes(self, track, bar):
        return sorted((n for n in self.idx.get((track, bar), [])), key=lambda n: n.slot)

    def riff_notes(self, bar, mode):
        """[(slot, len16, pitch)] of the riff in this bar, following the chord roots where the MIDI guitar only holds pads."""
        src, tr = bar, 0
        if 48 <= bar < 64:
            src = bar - 8 if bar < 56 else bar - 16
        elif 104 <= bar < 120:
            src, tr = 40 + (bar - 104) % 8, 1
        G = [(n.slot, (n.off - n.on) / 108.7, n.pitch + tr) for n in self.notes("Program:ElectricGuitar", src)]
        if mode == "m":                                        # the piano keeps the original riff on top of moving roots
            P = [(n.slot, (n.off - n.on) / 108.7, n.pitch) for n in self.notes("Piano", bar)]
            G = [x for x in G if x[2] < 70] + [x for x in P if x[2] >= 70 and x[0] not in [y[0] for y in G if y[2] < 70]]
        return sorted(G)
