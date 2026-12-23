#!/usr/bin/env python3
"""Light show for the radio's red/green status LED, on the beat of Bad Apple!!

    python tools/leds.py --video VIDEO --midi MIDI [--out build/leds.bin]     also prints a per-section table
    build_leds(song) -> bytes            song = song.load_song()

Format: 4 bytes little endian per event, sorted by time, no header: bits 0..23 ms from the start of the video, bit 24 red
on, bit 25 green on (absolute state; both = orange). The light is off before the first event; the last event is "off".

The language of the show: red = kick, green = clap, orange = hit (both). In the choruses each beat starts orange and then
takes the colour of the melody: green = the tune went up, red = it went down. Fills and section starts are read from
score.py, so the light follows what is played. STYLE and the constants below are the knobs.

Photosensitivity: 137 BPM = 2.3 flashes per second, so "every beat" already uses up the limit of 3 per second. Extra
excitement therefore comes from colour (orange -> red/green inside a flash is not a second flash) and length; only the
fills, the end of the build-up and one pickup every other chorus bar go faster, each for less than a second.
"""
import argparse
import bisect
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import score as A  # noqa: E402
import song as T  # noqa: E402

OFF, RED, GREEN, ORANGE = 0, 1, 2, 3
GAP = 55               # ms of darkness kept in front of every flash
FAST = 55              # ms, one flash of a fill
MIN_TAIL = 40          # ms, a second colour shorter than this is dropped

# bars -> (style, flash length in ms)
STYLE = [
    (0, 8, "beat", 90),         # intro: red kick, green clap
    (8, 16, "riff", 160),       # low string red; clap orange, turning green when the high riff note answers a 16th later
    (16, 24, "beat", 90), (24, 32, "beat", 110),            # verse 1
    (32, 48, "bridge", 200),    # kick red, clap orange -> green
    (48, 64, "melody", 200),    # chorus 1: every beat orange -> colour of the melody
    (64, 72, "riff", 160),      # interlude
    (72, 80, "beat", 110), (80, 88, "bridge", 200),         # verse 2
    (88, 96, "melody", 200),    # chorus 2
    (96, 100, "break", 326),    # no drums: two slow glows per bar in the colour of the melody
    (100, 104, "build", 0),     # drums return: short, longer, two-coloured, accelerating, one dark beat
    (104, 120, "melody", 220),  # finale in the new key
    (120, 125, "outro", 120),
]
CRASH = 220                                                   # ms, plain orange on the first beat of a section
CRASH_BARS = (0, 8, 16, 24, 32, 40, 48, 56, 64, 72, 80, 88, 104, 112)
FILL_SLOTS = {"small": [12, 13, 14, 15], "big": [8, 10, 11, 12, 13, 14, 15], "end": [12, 13, 14, 15],
              "trip": [8 + i * 4 / 3 for i in range(6)]}      # = the hits of arrange.Poly.fill_p (32nds left out)
BUILD_LAST = [0, 4, 6, 8, 9, 10, 11]                          # bar 103, then darkness until the finale


class Show:
    def __init__(self, song):
        self.s = song
        self.fl = {}                                          # onset ms -> [(ms, colour), ..., (ms, OFF)]
        self.lead = sorted(song.by_track("Saxophone"), key=lambda n: n.on)
        self.riff = {(n.bar, round(n.slot)) for n in song.by_track("Program:ElectricGuitar")
                     if n.pitch >= 70}
        self.cfg = {b: c for b0, b1, c in A.SECTIONS for b in range(b0, b1)}
        self.color = self.melody_colors()

    def ms(self, bar, slot=0.0):
        return int(round(self.s.ms(bar, slot)))               # the same tick on which the arranger starts the drum

    def melody_colors(self):
        """(bar, slot) of every melody note -> GREEN if it is higher than the note before, RED if lower."""
        out, prev, c = {}, None, RED
        for n in self.lead:
            if prev is not None:
                c = GREEN if n.pitch > prev else RED if n.pitch < prev else (RED + GREEN - c)
            out[n.bar, round(n.slot)] = c
            prev = n.pitch
        return out

    def flash(self, bar, slot, length, first, then=None):
        """One flash on the grid; with `then` the colour changes exactly one 16th after the onset."""
        t = self.ms(bar, slot)
        ev = [(t, first)]
        if then is not None and then != first:
            ev.append((self.ms(bar, slot + 1), then))
        self.fl[t] = ev + [(t + int(length), OFF)]

    # ------------------------------------------------------------------ styles; `end` = slot where a fill takes over
    def bar_beat(self, bar, length, end):
        for sl in range(0, end, 4):
            self.flash(bar, sl, length, GREEN if sl % 8 else RED)

    def bar_riff(self, bar, length, end):
        for sl in range(0, end, 4):
            if sl % 8 == 0:
                self.flash(bar, sl, length, RED)
            else:
                high = (bar, sl + 1) in self.riff
                self.flash(bar, sl, 200 if high else length, ORANGE, GREEN if high else None)

    def bar_bridge(self, bar, length, end):
        for sl in range(0, end, 4):
            if sl % 8 == 0:
                self.flash(bar, sl, 110, RED)
            else:
                self.flash(bar, sl, length, ORANGE, GREEN)

    def bar_melody(self, bar, length, end):
        for sl in range(0, end, 4):
            self.flash(bar, sl, length, ORANGE, self.color.get((bar, sl), GREEN if sl % 8 else RED))
        c = self.cfg[bar]
        if bar % 2 == 1 and c.get("hats", 1) > 1 and end == 16:     # the extra kick on the "and" of 4 (arrange.py, drums)
            self.flash(bar, 14, 90, self.color.get((bar, 14), RED))

    def bar_break(self, bar, length, end):
        for sl in (0, 8):
            self.flash(bar, sl, length, self.color.get((bar, sl), GREEN if sl else RED))

    def bar_build(self, bar, length, end):
        if bar == 103:
            for i, sl in enumerate(BUILD_LAST):
                self.flash(bar, sl, FAST if sl >= 8 else 90, GREEN if i % 2 else RED)
            return
        for sl in range(0, 16, 4):
            c = GREEN if sl % 8 else RED
            if bar == 102:
                self.flash(bar, sl, 200, ORANGE, c)
            else:
                self.flash(bar, sl, 70 if bar == 100 else 120, c)

    def bar_outro(self, bar, length, end):
        if bar == 124:
            self.flash(bar, 0, 450, ORANGE)                    # the last chord
            return
        self.flash(bar, 0, CRASH if bar == 120 else length, ORANGE if bar == 120 else RED)
        if bar < 122:
            self.flash(bar, 8, length, GREEN)

    # ------------------------------------------------------------------
    def build(self):
        for b0, b1, style, length in STYLE:
            for bar in range(b0, b1):
                fill = FILL_SLOTS[A.FILLS[bar]] if bar in A.FILLS else []
                getattr(self, "bar_" + style)(bar, length, int(fill[0]) if fill else 16)
                first = GREEN if fill and fill[0] == 12 else RED
                for i, sl in enumerate(fill):
                    room = (fill[i + 1] if i + 1 < len(fill) else 16) - sl
                    self.flash(bar, sl, FAST if room < 1.1 else 80, first if i % 2 == 0 else RED + GREEN - first)
                if bar in CRASH_BARS:
                    self.flash(bar, 0, CRASH, ORANGE)
        ev, on = [], sorted(self.fl)
        for i, t in enumerate(on):
            *stages, (end, _) = self.fl[t]
            if i + 1 < len(on):
                end = min(end, on[i + 1] - GAP)
            ev += [s for s in stages if s[0] == t or end - s[0] >= MIN_TAIL] + [(end, OFF)]
        return ev


def encode(events) -> bytes:
    return b"".join(struct.pack("<I", t | c << 24) for t, c in events)


def decode(blob):
    """-> [(ms, colour)], colour 0 off, 1 red, 2 green, 3 orange"""
    return [(v & 0xFFFFFF, v >> 24) for v, in struct.iter_unpack("<I", blob)]


def build_leds(song) -> bytes:
    return encode(Show(song).build())


# ------------------------------------------------------------------ figures (also used by the test)
def onsets(events, mask=ORANGE):
    """Times at which the light (or, with mask RED / GREEN, that LED alone) goes from dark to lit."""
    out, prev = [], 0
    for t, c in events:
        if c & mask and not prev & mask:
            out.append(t)
        prev = c
    return out


def peak_rate(times, a=0, b=1 << 24, win=1000):
    """(most onsets in any `win` ms that start in a..b, start of that window)"""
    best = (0, a)
    for i, t in enumerate(times):
        if a <= t < b:
            best = max(best, (bisect.bisect_left(times, t + win) - i, t), key=lambda x: x[0])
    return best


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    T.add_args(ap)
    ap.add_argument("--out", default=os.path.join(T.BUILD, "leds.bin"))
    a = ap.parse_args()
    song, path = T.from_args(a), a.out
    blob = build_leds(song)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(blob)
    ev = decode(blob)
    on = onsets(ev)
    print("bars      style    time (s)       flashes  per s  most in any 1 s")
    for b0, b1, style, _ in STYLE:
        t0, t1 = round(song.ms(b0)), round(song.ms(b1))
        n = sum(t0 <= t < t1 for t in on)
        k, t = peak_rate(on, t0, t1)
        print(f"{b0:3d}-{b1:3d}  {style:7s} {t0 / 1000:6.1f}-{t1 / 1000:6.1f}  {n:6d}  {n * 1000 / (t1 - t0):6.2f}  "
              f"{k} at {t / 1000:.1f} s")
    print(f"{len(ev)} events, {len(blob)} bytes, {len(on)} flashes, {ev[0][0]}..{ev[-1][0]} ms -> {path}")


if __name__ == "__main__":
    main()
