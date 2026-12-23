#!/usr/bin/env python3
"""The arrangement: Bad Apple!! for the radio's ONE audible tone generator (Tone1), synthesised with polysynth.py.

    python tools/arrange.py --video VIDEO --midi MIDI [--out build/music.bats3] [--plain] [--wav preview.wav]
    build(song, layers=None, mix=None) -> Stream3     layers: any subset of LAYERS, e.g. {"lead"} = a solo

The notes of the melody, riff and harmony parts are read from the user's MIDI file; bass, chords, drums, fills and echoes are
arranged here on top of the plan in score.py. Every note is a set of partials that sound at the same time as the melody.

Levels: every pitched partial is written as "loudness at the radio" (dB relative to LEAD = 0) and converted to an amplitude with
the measured speaker response (`amp`). The speaker's resonance (550-740 Hz) makes accompaniment cheap there: that is where the
riff and the chords live. Partials of equal pitch share one phase, so doublings add up instead of beating or cancelling."""
import argparse
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import song as T  # noqa: E402
import polysynth as P  # noqa: E402
import score as A  # noqa: E402

LAYERS = ("lead", "riff", "bass", "chords", "kick", "clap", "hat", "tom", "echo")
FS = P.FS
hz = T.hz_of_note

MIX = dict(
    LEVEL=33.0,       # amplitude (0..127) of a melody note at 830 Hz: overall loudness of everything
    LEAD=0.0,         # all in dB as heard, relative to the melody
    LEAD_HARM=-13.0,  # the chord tone that colours the melody from below
    RIFF=-1.6, BASS=-2.4, CHORDS=-5.0, ECHO=-7.0,
    SOLO=0.0,         # riff / bass / chords come up by this much when nobody sings
    KICK=33.0, CLAP=27.0, HAT=9.0, TOM=26.0,      # raw amplitudes at LEVEL 33 (not equalised), scaled with LEVEL
    FINALE=0.5,       # the melody comes up by this much from bar 104
    IMAGE=-28.0,      # all partials of one pitch together may not leave an image (at f + 2000 Hz) louder than this, dB re melody
    CEILING=100.0,    # largest amplitude (= gain 84): nothing louder was ever played on the radio, distortion rises with it
    IMAGE_FREE=-32.0, # the same where nobody sings
    DIP=0.72,         # the melody goes down to this under a clap
    VIBRATO=22,       # cents
    HOLE=6.0,         # most dB any pitch is lifted (the hole at 900-1200 Hz may partly be the phone's position; also avoids shrill highs)
)


def loud_db(f):
    """Loudness of a unit amplitude at the radio, dB (831 Hz: about 0)."""
    return P.resp_db(f) + T.a_weight_db(f)


class Poly(A.Score):
    def __init__(self, song, layers=None, mix=None, dom=None):
        super().__init__(song)
        self.dom = dom                                          # (Hz, heard reference dB) per tick, from the first pass
        self.m = dict(MIX, **(mix or {}))
        for k in ("KICK", "CLAP", "HAT", "TOM"):
            self.m[k] *= self.m["LEVEL"] / 33.0
        self.on = set(layers or LAYERS)
        self.x = P.Mixer(song.n_ms, seed=7)
        self.top_a = np.zeros(self.x.n, np.float32)            # strongest physical partial per tick, and its pitch
        self.top_f = np.zeros(self.x.n, np.float32)
        self.ref = np.zeros(self.x.n, np.float32)              # loudest partial as heard (linear)
        self.nev = 0
        self.used = {}
        self.log = []
        self.mel_f = np.zeros(self.x.n + 1)                    # melody pitch per tick, for collision checks
        self.mel_ph = np.zeros(self.x.n + 1)
        self.dip = np.ones(self.x.n + 1)
        self.idx = {}
        for n in song.notes:
            self.idx.setdefault((n.track, n.bar), []).append(n)

    # ------------------------------------------------------------------ primitives
    def amp(self, f, db):
        """Amplitude for a partial at f Hz to be heard db below/above the reference melody level."""
        return self.m["LEVEL"] * 10 ** ((db + np.minimum(-loud_db(f), self.m["HOLE"])) / 20)

    def image_room(self, f, k, n):
        """Largest amplitude (array) for all partials at f together. The 2 kHz steps mirror a partial at distance d from the
        strongest one (at D): images at f + 2000 (f < D) or 2D - f + 2000 (f > D), 20 log10(d / (2000 - d)) - 8.5 dB below
        it, in the region where the speaker is loudest. They must stay IMAGE dB under what is heard at that moment."""
        D, ref = self.dom[0][k:k + n], self.dom[1][k:k + n]
        d = np.abs(D - f)
        fi = np.where(f < D, f, 2 * D - f) + 2000.0
        lim = np.where(self.mel_g[k:k + n] > 0, self.m["IMAGE"], self.m["IMAGE_FREE"])
        room = ref + lim - loud_db(fi) + 8.5 - 20 * np.log10(np.maximum(d, 1.0) / (2000.0 - np.minimum(d, 1200.0)))
        return np.where((D > 0) & (d > 60), 10 ** (np.minimum(room, 60.0) / 20), 1e3)

    def note_top(self, f, k, a):
        n = len(a)
        t = a > self.top_a[k:k + n]
        self.top_a[k:k + n][t] = a[t]
        self.top_f[k:k + n][t] = f[t] if np.ndim(f) else f
        # (in the speaker's hole near 1080 Hz, which may partly be the phone's position, count the note as only 2 dB weaker)
        self.ref[k:k + n] = np.maximum(self.ref[k:k + n], a * 10 ** (np.maximum(loud_db(f), -self.m["HOLE"] - 2.0) / 20))

    @staticmethod
    def env(ms, att=4.0, rel=8.0, dec=0.0, sus=1.0):
        n = max(int(ms * FS / 1000), 16)
        k = np.arange(n) * 1000.0 / FS
        e = sus + (1 - sus) * np.exp(-k / dec) if dec else np.ones(n)
        up = np.clip((k + 0.25) / att, 0, 1)
        dn = np.clip((n * 1000.0 / FS - k - 0.25) / rel, 0, 1)
        return e * np.sin(np.pi / 2 * up) ** 2 * np.sin(np.pi / 2 * dn) ** 2

    def tone(self, layer, t0, f, db, e, avoid=True):
        """Static partial. Where the melody passes within 40 Hz it sings along (same pitch and phase) instead of beating."""
        if f < 400:
            return 1.0
        k = int(round(t0 * FS / 1000))
        n = min(len(e), self.x.n - k)
        if n < 16:
            return 1.0
        e = e[:n]
        mf = self.mel_f[k:k + n]
        near = (mf > 0) & (np.abs(mf - f) < 40) & avoid
        a, kept = self.amp(f, db) * e, 1.0
        if self.dom is None:
            self.note_top(f, k, a)
        else:                                                   # the room this pitch has left (doublings share it)
            used = self.used.setdefault(round(f), np.zeros(self.x.n, np.float32))
            cap = np.clip((self.image_room(f, k, n) - used[k:k + n]) / np.maximum(a, 1e-3), 0.0, 1.0)
            a = a * np.convolve(np.pad(cap, 6, "edge"), np.ones(13) / 13, "valid")       # 6 ms ramps
            kept = float(np.sum(cap * e * e) / np.sum(e * e))
            used[k:k + n] += a
        if layer not in self.on:                                # a solo keeps the levels it has in the full mix
            return kept
        th0 = 2 * np.pi * f * k / FS
        if near.mean() > 0.6:                                   # unison with the melody
            self.x.partial(k * 1000 / FS, np.where(mf > 0, mf, f), a * 0.7, eq=False, phase=self.mel_ph[k])
            return kept
        if near.any():
            a = a * np.convolve(np.where(near, 0.25, 1.0), np.ones(9) / 9, "same")
            a[:4] *= np.linspace(0, 1, 4)
            a[-4:] *= np.linspace(1, 0, 4)
        self.x.partial(k * 1000 / FS, f, a, eq=False, phase=th0 % (2 * np.pi))
        return kept                                             # share of the loudness the image limit left

    def burst(self, layer, t0, center, e, bw):
        self.nev += 1
        self.log.append((layer, t0))
        if layer in self.on:
            self.x.rng = np.random.default_rng(5000 + self.nev)     # the same hit in a solo and in the full mix
            self.x.noise(t0, center, e, bw)

    # ------------------------------------------------------------------ melody
    def melody(self, lead, cfg_of):
        n_all = self.x.n
        F, G = np.zeros(n_all), np.zeros(n_all)
        self.lead_on = []
        for i, n in enumerate(lead):
            prev, nxt = lead[i - 1] if i else None, lead[i + 1] if i + 1 < len(lead) else None
            t0, t1 = self.t(n.bar, n.slot), n.off
            if nxt is not None and nxt.on - n.off < 25:
                t1 = self.t(nxt.bar, nxt.slot)
            a, b = int(round(t0 * 2)), int(round(t1 * 2))
            N, k = b - a, np.arange(b - a) / 2.0                 # k in ms
            p = n.pitch + 12
            f0 = float(hz(p))
            slots = round((n.off - n.on) / 108.7)
            joined = prev is not None and n.on - prev.off < 25
            if joined and 0 < abs(prev.pitch - n.pitch) <= 2:
                cents = 100.0 * (prev.pitch - n.pitch) * np.exp(-k / 5.0)
            else:
                cents = -85.0 * np.exp(-k / 9.0)
            vib = self.m["VIBRATO"] * (1.0 if slots >= 3 else 0.6)
            cents = cents + np.interp(k, [90, 210], [0, vib]) * np.sin(2 * np.pi * 5.7 * np.maximum(k - 90, 0) / 1000)
            f = f0 * 2 ** (cents / 1200)
            acc = 1.0 if n.slot % 8 < 0.5 else 0.96 if n.slot % 4 < 0.5 else 0.92
            e = acc * (0.80 + 0.20 * np.exp(-k / 55.0)) * (1 + 0.25 * np.exp(-k / 14.0))
            if slots >= 3:
                e = e * np.interp(k, [150, 330], [1.0, 1.10])
            att = 5.0 if joined else 7.0
            e *= (0.45 if joined else 0.0) + (0.55 if joined else 1.0) * np.sin(np.pi / 2 * np.clip(k / att, 0, 1)) ** 2
            same = nxt is None or nxt.pitch == n.pitch or nxt.on - n.off >= 25
            lo, rel = (0.0, 16.0) if same else (0.45, 8.0)
            e *= lo + (1 - lo) * np.sin(np.pi / 2 * np.clip((N / 2.0 - k) / rel, 0, 1)) ** 2
            F[a:b] = f
            G[a:b] = self.amp(f0, self.m["LEAD"]) * e * cfg_of[n.bar].get("level", 1.0)
            if n.bar >= 104 or n.bar == 103 and n.slot > 11:
                G[a:b] *= 10 ** (self.m["FINALE"] / 20)
            self.lead_on.append((n, t0))
            self.log.append(("lead", t0))
            # colour: the nearest chord tone 3..7 semitones below, quietly
            q = self.harmony_below(p, self.chord(n.bar, n.slot))
            if p - q <= 7 and cfg_of[n.bar].get("beta", 0) > 0.35:
                self.harm.append((t0, q, self.m["LEAD_HARM"], (t1 - t0) if slots >= 3 or cfg_of[n.bar].get("hold") == 2 else 110))
        self.mel_f[:n_all] = F
        self.mel_ph[1:] = 2 * np.pi / FS * np.cumsum(F)
        self.mel_g = G
        if self.dom is None:
            self.note_top(np.where(F > 0, F, 700.0), 0, G)

    def add_melody(self):
        if "lead" not in self.on:
            return
        g = self.mel_g * self.dip[:-1]
        f = np.where(self.mel_f[:-1] > 0, self.mel_f[:-1], 700.0)
        # one long partial: the phase runs on from note to note (gain is 0 in the gaps)
        th = np.concatenate([[0.0], 2 * np.pi / FS * np.cumsum(f)])
        self.mel_ph = th
        self.x.partial(0, f, g, eq=False, phase=0.0)

    # ------------------------------------------------------------------ instruments
    def pluck_p(self, t, dur, pitch, db, bass=0.0, bright=1.0, layer="riff"):
        """The riff string. Low notes speak through their 2nd and 3rd harmonic, high notes through the note itself."""
        self.log.append((layer, t))
        f = float(hz(pitch))
        dur = max(dur, 60.0)
        e = self.env(dur + 25, 3.5, 30.0, 80.0, 0.50)
        if f < 450:
            kept = self.tone(layer, t, 2 * f, db, e)            # what it may not have goes to the 3rd harmonic
            self.tone(layer, t, 3 * f, db - 8.0 + 7.0 * (1 - kept), self.env(dur * 0.8, 3.5, 25.0, 45.0, 0.35) * bright)
        else:
            self.tone(layer, t, f, db, e)
            if 2 * f < 1500:                                    # an octave "tick", as a fast decaying partial
                self.tone(layer, t, 2 * f, db - 5.0, self.env(34, 3.5, 12.0, 12.0, 0.1) * bright)
        if bass:
            self.bass_p(t, dur, pitch - 12, self.m["BASS"] + (db - self.m["RIFF"]), bright)

    def bass_p(self, t, dur, pitch, db, bright=1.0):
        """Bass note (octave 2-3): partials 3, 4, 5 of it; the ear adds the fundamental the speaker cannot play."""
        self.log.append(("bass", t))
        u = float(hz(pitch))
        kept = 1.0
        for h, d, dec in ((3, 0.0, 90.0), (4, -2.0, 70.0), (5, -11.0, 35.0), (6, -13.0, 25.0)):
            if 420 < h * u < 1250:
                r = self.tone("bass", t, h * u, db + d - (3 * (1 - bright) if h > 3 else 0) + (4 * (1 - kept) if h == 4 else 0),
                              self.env(dur + 20, 4.0, 25.0, dec, 0.5))
                kept = r if h == 3 else kept

    def chord_p(self, t, dur, chord, db, layer="chords", alt=False, att=6.0):
        """Triad in close position between A4 and A5, under the melody."""
        self.log.append((layer, t))
        k = int(t * 2)
        mf = self.mel_f[min(k + 40, self.x.n - 1)]
        root, q, tri, col = A.CHORDS[chord]
        ps = [70 + (A.PC[x] - 70) % 12 for x in tri.split()]    # A#4 .. A5
        if alt and q == "m":
            ps[0] = 70 + (A.PC[col.split()[0]] - 70) % 12       # D#m7 colour instead of the root
        lost = 0.0
        for p in sorted(ps):                                    # from the bottom up: a limited low note lifts the next one
            f = float(hz(p))
            if mf and f > mf + 40:                              # stay below the melody
                p, f = p - 12, f / 2
            lost = 1 - self.tone(layer, t, f, db - (2 if f < 500 else 0) + 3 * lost, self.env(dur + 40, att, 45.0, 110.0, 0.6))

    # ------------------------------------------------------------------ drums
    def kick_p(self, t, lv=1.0, n=62):
        self.log.append(("kick", t))
        if "kick" not in self.on:
            return
        k = np.arange(n * 2) / 2.0
        f = 235 + 1050 * np.exp(-k / 12.0)
        e = np.clip(k / 2.5, 0, 1) * np.exp(-np.maximum(k - 22, 0) / 16.0) * np.clip((n - k) / 6, 0, 1)
        self.x.partial(t, f, self.m["KICK"] * lv * e * 10 ** (np.interp(k, [0, 12, 20], [5, 2, 0]) / 20), eq=False, phase=0.0)

    def clap_p(self, t, lv=1.0, n=80, bursts=True, tau=17.0, center=1650.0, bw=1000.0, dip=True):
        k = np.arange(n * 2) / 2.0
        hold = 24 if bursts else 10
        e = np.exp(-np.maximum(k - hold, 0) / tau) * np.clip(k / 1.5, 0, 1) * np.clip((n - k) / 8, 0, 1)
        if bursts:
            e *= np.where((k < 24) & (k % 8 >= 6), 0.4, 1.0)
        self.burst("clap", t, center, self.m["CLAP"] * lv * e, bw)
        if dip:
            a = int(t * 2)
            d = 1 - (1 - self.m["DIP"]) * min(lv, 1.0) * np.convolve(e, np.ones(13) / 13, "same")
            self.dip[a:a + len(d)] = np.minimum(self.dip[a:a + len(d)], d[:max(0, len(self.dip) - a)])

    def hat_p(self, t, lv=1.0, n=14):
        k = np.arange(n * 2) / 2.0
        e = np.clip(k / 1.5, 0, 1) * np.exp(-np.maximum(k - 3, 0) / 3.5) * np.clip((n - k) / 3, 0, 1)
        self.burst("hat", t, 2050.0, self.m["HAT"] * lv * e, 700.0)

    def tom_p(self, t, f0, lv=1.0, n=120):
        self.log.append(("tom", t))
        if "tom" not in self.on:
            return
        f0 = max(f0, 430.0)
        k = np.arange(n * 2) / 2.0
        f = f0 * (1 + 0.8 * np.exp(-k / 9.0) + 0.2 * np.exp(-k / 45.0))
        e = np.clip(k / 3.0, 0, 1) * np.exp(-np.maximum(k - 15, 0) / 38.0) * np.clip((n - k) / 10, 0, 1)
        g = 10 ** (np.clip(-P.resp_db(f), -7, 4) / 20)
        self.x.partial(t, f, self.m["TOM"] * 1.6 * lv * e * g, eq=False, phase=0.0)

    # ------------------------------------------------------------------ the score
    def drums(self, bar, cfg):
        S = lambda a: self.t(bar, a)
        kk, cc, h = cfg.get("kick", 1.0), cfg.get("clap", 1.0), cfg.get("hats", 1)
        fill = A.FILLS.get(bar)
        end = {"trip": 8, "small": 13, "big": 8, "end": 12}.get(fill, 16)
        for sl in (2, 6, 10, 14):
            self.hat_p(S(sl), 1.0 if sl < end else 0.0)
        if h > 1:
            for sl in (3, 7, 11, 15):
                self.hat_p(S(sl), 0.65 if sl < end else 0.0, 10)
        for sl in (0, 4, 8, 12):
            if sl < end or fill in ("small", "big") and sl == 12 or sl == 8:
                self.kick_p(S(sl), kk)
        if bar % 2 == 1 and h > 1 and cfg["kind"] != "intro" and end == 16:
            self.kick_p(S(14), kk * 0.75, 50)
        for sl in (4, 12):
            if sl < end:
                self.clap_p(S(sl), cc)
        self.fill_p(bar, fill)

    def fill_p(self, bar, kind):
        S = lambda a: self.t(bar, a)
        if kind == "trip":
            for i in range(6):
                self.tom_p(S(8 + i * 4 / 3), (640, 600, 560, 520, 480, 440)[i])
                self.clap_p(S(8 + i * 4 / 3), 0.6, 50, bursts=False)
        elif kind == "small":
            for i, sl in enumerate((13, 14, 15)):
                self.clap_p(S(sl), 0.55 + 0.13 * i, 55, bursts=False, center=1500 + 80 * i)
        elif kind == "big":
            for i, sl in enumerate((8, 10, 11)):
                self.tom_p(S(sl), (640, 560, 480)[i])
            for i in range(8):
                self.clap_p(S(12 + i / 2), 0.42 + 0.06 * i, 42, bursts=False, tau=11.0, center=1400 + 60 * i)
        elif kind == "end":
            for i, sl in enumerate((12, 13, 14, 15)):
                self.tom_p(S(sl), (600, 540, 480, 440)[i], 0.9 - 0.1 * i)

    def song_bar(self, bar, cfg):
        m = self.m
        S = lambda a: self.t(bar, a)
        lv = 20 * np.log10(cfg["level"])
        riff = self.riff_notes(bar, cfg["riff"])
        if cfg.get("pad"):
            riff = [(sl, min(ln, 1.0), p) for sl, ln, p in riff]
            free = [x for x in range(16) if not any(sl - 0.05 <= x < sl + ln - 0.1 for sl, ln, p in riff)]
        for sl, ln, p in riff:
            root = abs(sl) < 0.1 or abs(sl - 8) < 0.1
            self.pluck_p(S(sl), S(sl + ln) - S(sl), p, m["RIFF"] + lv, bass=float(root and p < 70))
        if cfg.get("pad"):
            for i, sl in enumerate(free):
                self.chord_p(S(sl), S(sl + 1.4) - S(sl), self.chord(bar, sl), m["CHORDS"] + lv, alt=i % 2 == 1)
        self.drums(bar, cfg)

    def riff_bar(self, bar, cfg):
        m = self.m
        S = lambda a: self.t(bar, a)
        R = self.riff_notes(bar, "g")
        up = 12 if cfg.get("up") else 0
        for sl, ln, p in R:
            self.pluck_p(S(sl), S(sl + ln) - S(sl) - 2, p, m["RIFF"] + 3 + m["SOLO"], layer="riff")
            if up:                                              # second half of the interlude: an octave on top
                self.tone("riff", S(sl), float(hz(p + 12)) * (2 if p < 57 else 1), m["RIFF"] - 1 + m["SOLO"],
                          self.env(S(sl + min(ln, 1.0)) - S(sl), 3.5, 25.0, 60.0, 0.4))
        low = [r for r in R if r[2] < 70]
        if cfg["pad"]:
            H = self.notes("Horn", bar) if 64 <= bar < 72 else None
            HH = [(n.slot, (n.off - n.on) / 108.7, n.pitch) for n in H] if H else [(a, b, p - 5) for a, b, p in R]
            for sl, ln, p in HH:
                self.pluck_p(S(sl), S(sl + ln) - S(sl) - 2, p, m["RIFF"] - 1 + m["SOLO"], bass=float(p < 64), layer="riff")
        else:
            r = {63: 63, 68: 56, 66: 54}
            for sl in (0, 2, 6, 8, 10, 14):
                cur = [x for x in low if x[0] <= sl + 0.1]
                p = r.get(cur[-1][2], 63) if cur else 63
                self.bass_p(S(sl), S(sl + 1.6) - S(sl), p - 12, m["BASS"] + 2 + m["SOLO"])
        self.drums(bar, cfg)

    def intro_bar(self, bar, cfg):
        m = self.m
        S = lambda a: self.t(bar, a)
        grow = np.clip((bar + 2) / 6.0, 0.4, 1.0)
        for sl in (0, 2, 3, 6, 8, 10, 11, 14):
            p = 63 if sl not in (3, 11) else 66 if bar % 4 == 3 else 58
            if bar == 7 and sl > 7:
                break
            if bar % 4 == 3 and sl in (10, 14):
                p = 61
            d = 1.6 if sl % 4 == 2 and sl not in (2, 10) else 1.0
            self.bass_p(S(sl), S(sl + d) - S(sl), p - 12, m["BASS"] + 4 + m["SOLO"] + 20 * np.log10(0.8 + 0.2 * grow), 0.6 + 0.4 * grow)
        if cfg.get("teaser"):
            for sl, ln, p in self.riff_notes(8 + bar % 4, "g"):
                x = (bar - 4 + sl / 16) / 4
                if bar == 7 and sl > 7:
                    break
                self.pluck_p(S(sl), S(sl + ln) - S(sl) - 2, p, m["RIFF"] + m["SOLO"] - 6 + 8 * x, bright=0.25 + 0.75 * x)
        else:
            if bar >= 2:
                for sl in (3, 6, 11):
                    self.chord_p(S(sl), 90, "D#m", m["CHORDS"] + 3 + m["SOLO"], alt=True)
            if bar % 2 == 0:
                for sl, a in ((13, .35), (14, .5), (15, .4)):
                    self.clap_p(S(sl), a, 30, bursts=False, tau=9.0)
            else:
                self.kick_p(S(14), 0.8, 50)
        self.drums(bar, cfg)
        if bar == 0:
            self.clap_p(S(0), 0.7, 220, bursts=False, tau=65.0)

    def break_bar(self, bar, cfg):
        m = self.m
        S = lambda a: self.t(bar, a)
        for h in (0, 8):
            ch = self.chord(bar, h)
            for j in range(4):
                a, b = S(h + 2 * j), S(h + 2 * j + 2)
                self.chord_p(a, b - a - 10, ch, m["CHORDS"] + 3, alt=j % 2 == 1, att=12.0)
            root = {"D#m": 51, "B": 47, "C#": 49, "A#": 46}[ch]
            self.bass_p(S(h), S(h + 6) - S(h), root, m["BASS"] + 1)
        for sl in (4, 12):
            self.hat_p(S(sl), 1.0)
        for sl in (2, 6, 10, 14):
            self.hat_p(S(sl), 0.6, 10)
        if bar % 4 == 0:
            self.kick_p(S(0))

    def build_bar(self, bar, cfg):
        m, i = self.m, bar - 100
        S = lambda a: self.t(bar, a)
        for sl, ln, p in self.riff_notes(bar, "m"):
            if i == 3 and sl > 11.5:
                break
            self.pluck_p(S(sl), S(sl + min(ln, 1.0)) - S(sl), p, m["RIFF"], bass=float(sl < 0.1 and p < 70))
        for sl in {0: (0, 4, 8, 12), 1: (0, 4, 8, 12), 2: (0, 2, 4, 6, 8, 10, 12, 14), 3: (0, 2, 4, 6, 8, 10)}[i]:
            self.kick_p(S(sl), 0.9, 52)
        roll = {0: (4, 12), 1: (4, 7, 12, 15), 2: (1, 3, 5, 7, 9, 11, 13, 15), 3: [x / 2 for x in range(0, 24)]}[i]
        for sl in roll:
            x = (i + sl / 16) / 4
            self.clap_p(S(sl), 0.40 + 0.45 * x, 45 if i < 3 else 38, bursts=False, center=1350 + 500 * x, tau=11.0)
        if i == 3:                                              # rising sweep under the pickup B D
            n = int(S(16) - S(12)) - 12
            k = np.arange(n * 2) / 2.0
            f = np.geomspace(430, 1150, n * 2)
            if "chords" in self.on:
                self.x.partial(S(12), f, self.amp(f, m["CHORDS"] + 3) * np.linspace(0.4, 1.0, n * 2)
                               * np.clip(k / 10, 0, 1) * np.clip((n - k) / 10, 0, 1), eq=False, phase=0.0)

    def stroke(self, layer, t, parts, top, tau, longest, rel=28.0):
        """Struck chord for the exposed outro. The chip cannot play softer than amplitude 17: a slow fade would end in a constant
        tone. So the stroke decays only down to that floor, is released there and leaves a rest: a fade = lower, shorter strokes."""
        self.log.append((layer, t))
        floor = P.GAIN_OFFSET + 3.0
        ms = min(tau * np.log(max(top / floor, 1.2)), longest)
        n = int((ms + rel) * FS / 1000)
        k = np.arange(n) * 1000.0 / FS
        e = np.exp(-np.minimum(k, ms) / tau) * np.sin(np.pi / 2 * np.clip((k + 0.25) / 4.0, 0, 1)) ** 2
        e *= np.sin(np.pi / 2 * np.clip((ms + rel - k) / rel, 0, 1)) ** 2
        if layer in self.on and self.dom is not None:
            tot = sum(w for _, w in parts)
            for q, w in parts:                                  # the heaviest part is B4, off the speaker's resonance: a softer floor
                f = float(hz(q))
                self.x.partial(t, f, top * w / tot * e, eq=False, phase=(2 * np.pi * f * t / 1000.0) % (2 * np.pi))

    def outro_p(self):
        """The guitar on E in its 3-3-2 rhythm as power chords (B4 E5), each with a softer echo in the rest after it; the fade is made of
        shorter strokes; a heartbeat stays; one last E minor chord."""
        S = self.t
        G = [n for b in range(120, 124) for n in self.notes("Program:ElectricGuitar", b)]
        T0, T1 = S(120), S(124)
        fade = lambda t: float(np.interp(t, [T0, T0 + 1500, T1], [0.0, -1.0, -9.0]))
        for i, n in enumerate(G):
            t = S(n.bar, n.slot)
            gap = (S(G[i + 1].bar, G[i + 1].slot) if i + 1 < len(G) else T1) - t
            low = 71 if n.pitch % 12 == 4 else 69                # B under E, A under D
            self.stroke("riff", t, ((low, 1.0), (n.pitch, 0.42)), 72 * 10 ** (fade(t) / 20), 130.0, gap * 0.62)
            if gap > 300:
                self.stroke("echo", t + 2 * 108.7, ((low, 1.0), (n.pitch, 0.42)), 34 * 10 ** (fade(t) / 40), 90.0, 70.0)
        for b in range(120, 124):
            self.kick_p(S(b), 0.85 * 10 ** (fade(S(b)) / 20))
            self.hat_p(S(b, 8), 10 ** (fade(S(b)) / 20))
        self.stroke("chords", T1, ((71, 1.0), (76, 0.40), (79, 0.45)), 80.0, 420.0, 700.0, 60.0)

    def echoes_p(self, lead):
        for i, n in enumerate(lead):
            nxt = lead[i + 1] if i + 1 < len(lead) else None
            gap = (nxt.on if nxt else self.t(120)) - n.off
            if gap < 60:
                continue
            for j, src in enumerate(lead[max(0, i - 2):i + 1]):
                if (j + 1) * 108.7 > min(gap - 8, 640) + 10:
                    break
                t = n.off + 4 + j * 108.7
                self.log.append(("echo", t))
                self.tone("echo", t, float(hz(src.pitch + 12)), self.m["ECHO"] - 1.2 * j, self.env(115, 5.0, 25.0, 50.0, 0.5), avoid=False)

    # ------------------------------------------------------------------ everything
    def build(self):
        lead = sorted(self.s.by_track("Saxophone"), key=lambda n: n.on)
        cfg_of = {b: c for b0, b1, c in A.SECTIONS for b in range(b0, b1)}
        self.harm = []
        self.melody(lead, cfg_of)
        f = np.where(self.mel_f[:-1] > 0, self.mel_f[:-1], 700.0)
        self.mel_ph = np.concatenate([[0.0], 2 * np.pi / FS * np.cumsum(f)])
        for t, q, db, d in self.harm:
            self.tone("lead", t, float(hz(q)), db, self.env(d, 6.0, 25.0))
        self.echoes_p(lead)
        for b in range(0, 120):
            cfg = cfg_of[b]
            {"intro": self.intro_bar, "riff": self.riff_bar, "song": self.song_bar, "break": self.break_bar,
             "build": self.build_bar}[cfg["kind"]](b, cfg)
        for b in (8, 16, 24, 32, 40, 48, 56, 64, 72, 80, 88, 104, 112):          # section starts: crash
            self.clap_p(self.t(b), 0.75, 170, bursts=False, tau=45.0)
        self.outro_p()
        if self.dom is None:                                    # first pass: only what the image limit needs
            ref = self.ref.copy()
            for q in (1, 2, 4, 8, 16, 30):                      # hold it for 30 ms, so releases are not squeezed
                ref[q:] = np.maximum(ref[q:], ref[:-q])
            return np.where(self.top_a > 0.5, self.top_f, 0.0), 20 * np.log10(np.maximum(ref, 1e-3))
        self.add_melody()
        st = self.x.finish(ceiling=self.m["CEILING"])
        self.limited = self.x.limited
        return st


def make(song, layers=None, mix=None):
    """-> (Poly, Stream3). The first pass finds the strongest partial at every tick, the second one writes the music."""
    p = Poly(song, layers, mix, dom=Poly(song, None, mix).build())
    return p, p.build()


def build(song, layers=None, mix=None) -> P.Stream3:
    return make(song, layers, mix)[1]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    T.add_args(ap)
    ap.add_argument("--out", default=os.path.join(T.BUILD, "music.bats3"))
    ap.add_argument("--plain", action="store_true", help="do not set the \"interpolate the gain at 4 kHz\" flag (less work for the radio)")
    ap.add_argument("--wav", help="also write what it sounds like through the measured response of the radio (WAV)")
    a = ap.parse_args()
    p, st = make(T.from_args(a))
    errs = P.check3(st)
    blob = P.pack3(st, interp=not a.plain)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "wb") as fh:
        fh.write(blob)
    z = np.abs(p.x.zm)
    print("check:", errs or "OK", f"| {len(blob):,} B -> {a.out} | limiter active {p.limited * 100:.2f}% | |Z| 99% {np.percentile(z, 99):.0f}, max {z.max():.0f}")
    if a.wav:
        T.write_wav(a.wav, P.radio(P.render3(st, interp=not a.plain)))
        print("wrote", a.wav)
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
