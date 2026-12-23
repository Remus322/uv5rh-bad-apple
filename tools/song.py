#!/usr/bin/env python3
"""The song: notes of the user's MIDI file placed on the time line of the user's video, plus small audio helpers.

    load_song(video, midi) -> Song        notes aligned to the video, grid helper ms(bar, slot), length n_ms
    add_args(parser), from_args(args)     the --video / --midi options shared by the scripts

The time map is found by analysing the soundtrack of the video (about 20 s) and kept in build/align_cache.json for later runs with
the same two files.
"""
import hashlib
import json
import os
import sys
import wave
from dataclasses import dataclass

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BUILD = os.path.join(ROOT, "build")
sys.path.insert(0, HERE)
import midi_align as M  # noqa: E402

ALIGN_CACHE = os.path.join(BUILD, "align_cache.json")
WORD_PER_HZ = 10.32444       # BK4819 tone word per Hz
OUT_SR = 48000
BPM = 137.0                  # tempo of the MIDI file
NEEDED = ("Saxophone", "Program:ElectricGuitar", "Piano", "Horn")        # tracks that score.py / arrange.py read


def hz_of_note(n):
    return 440.0 * 2.0 ** ((np.asarray(n, float) - 69.0) / 12.0)


def a_weight_db(hz):
    f2 = np.maximum(np.asarray(hz, float), 1.0) ** 2
    r = (12194 ** 2 * f2 * f2) / ((f2 + 20.6 ** 2) * np.sqrt((f2 + 107.7 ** 2) * (f2 + 737.9 ** 2)) * (f2 + 12194 ** 2))
    return 20 * np.log10(r) + 2.0


def _filt(x, sr, dbfun, block=1 << 20):
    n = len(x) + sr // 10
    nfft = 1 << int(np.ceil(np.log2(n)))
    X = np.fft.rfft(x, nfft)
    X *= 10 ** (dbfun(np.fft.rfftfreq(nfft, 1 / sr)) / 20)
    return np.fft.irfft(X, nfft)[:len(x)]


def write_wav(path, x, sr: int = OUT_SR, peak=0.9):
    x = np.asarray(x, float)
    x = x * (peak / (np.max(np.abs(x)) + 1e-9))
    with wave.open(path, "wb") as w:
        w.setnchannels(1 if x.ndim == 1 else x.shape[1])
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((x * 32767).astype("<i2").tobytes())


# ------------------------------------------------------------------ the song
@dataclass
class SNote:
    on: float      # ms in the video
    off: float
    pitch: int
    vel: int
    amp: float     # velocity x CC7 x CC11
    track: str     # MIDI track name: Saxophone, Program:ElectricGuitar, Cello, Piano, Horn, BassDrum, Cymbal, Bongo
    bar: int       # bar index (0-based, 4/4)
    slot: float    # position in the bar in 16ths, 0 <= slot < 16


class Song:
    """notes: aligned notes. ms(bar, slot): video time of a grid position (slot in 16ths, may exceed 16).
    n_ms: length of the video soundtrack."""

    def __init__(self, tmap, notes, n_ms, bpm=BPM):
        self.tmap, self.notes, self.n_ms = tmap, notes, n_ms
        self.s16 = 60.0 / bpm / 4

    def ms(self, bar, slot=0.0):
        return float(self.tmap((bar * 16 + slot) * self.s16)) * 1000.0

    def by_track(self, name):
        return [n for n in self.notes if n.track == name]


def _digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def load_song(video=None, midi=None, cache=ALIGN_CACHE) -> Song:
    """Without arguments: the files given by --video / --midi of the last from_args(), else by the environment variables
    BADAPPLE_VIDEO and BADAPPLE_MIDI (also seen by worker processes)."""
    video, midi = video or os.environ.get("BADAPPLE_VIDEO"), midi or os.environ.get("BADAPPLE_MIDI")
    if not video or not midi:
        sys.exit("give your own copies of the video and the MIDI file: --video FILE --midi FILE (docs/VIDEO-FILE.md)")
    try:
        mf = M.parse_midi(midi)
    except ValueError as e:
        sys.exit(f"{midi}: {e}")
    names = {t.index: t.name for t in mf.tracks}
    missing = [n for n in NEEDED if n not in names.values()]
    if missing:
        sys.exit(f"{midi}: no track named {', '.join(missing)}. The arrangement is written for one particular MIDI file "
                 "(docs/VIDEO-FILE.md); for any other source write your own BAT3 stream with tools/polysynth.py")
    raw = M.extract_notes(mf)
    key, c = _digest(video) + _digest(midi), None
    if os.path.exists(cache):
        with open(cache) as f:
            c = json.load(f)
    if not c or c.get("key") != key:
        x = M.load_audio(video)
        tmap, _, _ = M.align_midi(x, raw, None, None, "auto", log=lambda *_: None)
        c = dict(offset=tmap.offset, scale=tmap.scale, km=list(map(float, tmap.km)), kd=list(map(float, tmap.kd)),
                 n_ms=int(len(x) / M.SR * 1000), key=key)
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        with open(cache, "w") as f:
            json.dump(c, f)
    tmap, n_ms = M.TimeMap(c["offset"], c["scale"], c["km"], c["kd"]), c["n_ms"]
    s16 = 60.0 / BPM / 4
    out = []
    for n in raw:
        p = (n.start + 1e-3) / s16
        out.append(SNote(float(tmap(n.start)) * 1000, float(tmap(n.end)) * 1000, n.pitch, n.vel, n.amp,
                         names[n.track], int(p // 16), max(0.0, round(p % 16, 2) if p % 16 > 0.05 else 0.0)))
    return Song(tmap, out, n_ms)


def add_args(ap):
    ap.add_argument("--video", help="your copy of the video (its soundtrack gives the timing); default: $BADAPPLE_VIDEO")
    ap.add_argument("--midi", help="your copy of the MIDI file; default: $BADAPPLE_MIDI")


def from_args(a) -> Song:
    for var, v in (("BADAPPLE_VIDEO", a.video), ("BADAPPLE_MIDI", a.midi)):
        if v:
            if not os.path.isfile(v):
                sys.exit(f"{v}: file not found")
            os.environ[var] = os.path.abspath(v)
    return load_song()


# bar ranges (0-based), for the tables printed by the checks
SECTIONS = [("intro (drums)", 0, 8), ("riff", 8, 16), ("verse 1", 16, 32), ("bridge 1", 32, 48), ("chorus 1", 48, 64),
            ("interlude", 64, 72), ("verse 2", 72, 88), ("bridge/chorus 2", 88, 104), ("key change", 104, 120),
            ("outro", 120, 124)]
