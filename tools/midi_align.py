#!/usr/bin/env python3
"""MIDI file reader, and the alignment of a MIDI file to the soundtrack of a video (used by song.py).

    parse_midi(path) -> MidiFile, extract_notes(midi) -> [Note], load_audio(path) -> mono float32 (ffmpeg)
    align_midi(audio, notes) -> TimeMap: MIDI seconds -> video seconds. Coarse search on the harmony (chroma), fine search on
    the note onsets, then a piecewise linear correction (docs/MUSIC.md "Alignment").
"""
from __future__ import annotations

import math
import os
import struct
import subprocess
from dataclasses import dataclass, field

import numpy as np

FFMPEG = os.environ.get("FFMPEG", "ffmpeg")

# --------------------------------------------------------------------------------------------
# Standard MIDI File parser (type 0 / 1, running status, tempo map, meta + sysex skipping)
# --------------------------------------------------------------------------------------------

@dataclass
class MidiEvent:
    tick: int
    kind: str            # 'on', 'off', 'cc', 'prog', 'tempo', 'name', 'pb', 'other'
    ch: int = -1
    a: int = 0
    b: int = 0
    text: str = ""
    order: int = 0       # file order inside the track (stable sort)


@dataclass
class MidiTrack:
    index: int
    name: str = ""
    events: list = field(default_factory=list)


@dataclass
class MidiFile:
    fmt: int
    division: int
    tracks: list
    tempo_map: list      # [(tick, us_per_quarter)]

    def tick_to_sec_fn(self):
        """Vectorisable tick->seconds conversion from the (merged) tempo map."""
        tm = sorted(self.tempo_map, key=lambda x: x[0]) or [(0, 500000)]
        if tm[0][0] != 0:
            tm = [(0, 500000)] + tm
        ticks = np.array([t for t, _ in tm], dtype=np.float64)
        uspq = np.array([u for _, u in tm], dtype=np.float64)
        sec_per_tick = uspq / 1e6 / self.division
        base = np.zeros(len(tm))
        for i in range(1, len(tm)):
            base[i] = base[i - 1] + (ticks[i] - ticks[i - 1]) * sec_per_tick[i - 1]

        def f(tick):
            t = np.asarray(tick, dtype=np.float64)
            i = np.searchsorted(ticks, t, side="right") - 1
            i = np.clip(i, 0, len(ticks) - 1)
            return base[i] + (t - ticks[i]) * sec_per_tick[i]
        return f


def _read_vlq(d: bytes, p: int):
    v = 0
    while True:
        c = d[p]
        p += 1
        v = (v << 7) | (c & 0x7F)
        if not c & 0x80:
            return v, p


def parse_midi(path: str) -> MidiFile:
    with open(path, "rb") as f:
        d = f.read()
    if d[:4] != b"MThd":
        raise ValueError("not a Standard MIDI File")
    hlen = struct.unpack(">I", d[4:8])[0]
    fmt, ntrk, div = struct.unpack(">HHH", d[8:14])
    if div & 0x8000:
        raise ValueError("SMPTE time division not supported")
    p = 8 + hlen
    tracks, tempo = [], []
    for ti in range(ntrk):
        while d[p:p + 4] != b"MTrk":            # skip alien chunks
            clen = struct.unpack(">I", d[p + 4:p + 8])[0]
            p += 8 + clen
        tlen = struct.unpack(">I", d[p + 4:p + 8])[0]
        q, end = p + 8, p + 8 + tlen
        p = end
        trk = MidiTrack(ti)
        tick, status, order = 0, 0, 0
        while q < end:
            dt, q = _read_vlq(d, q)
            tick += dt
            c = d[q]
            if c & 0x80:
                q += 1
                if c < 0xF0:
                    status = c            # running status only for channel messages
            else:
                c = status                # running status: c is first data byte
                if not c:
                    raise ValueError("running status without a status byte")
            order += 1
            if c == 0xFF:                 # meta
                mtype = d[q]
                ln, q = _read_vlq(d, q + 1)
                data = d[q:q + ln]
                q += ln
                if mtype == 0x51 and ln == 3:
                    us = (data[0] << 16) | (data[1] << 8) | data[2]
                    tempo.append((tick, us))
                    trk.events.append(MidiEvent(tick, "tempo", a=us, order=order))
                elif mtype == 0x58 and ln >= 2:
                    trk.events.append(MidiEvent(tick, "timesig", a=data[0], b=1 << data[1], order=order))
                elif mtype in (0x03, 0x04) and not trk.name:
                    trk.name = data.decode("latin-1", "replace").strip()
                elif mtype == 0x2F:
                    break
                continue
            if c in (0xF0, 0xF7):          # sysex
                ln, q = _read_vlq(d, q)
                q += ln
                continue
            if c >= 0xF0:                  # stray system common/realtime (not legal in SMF)
                continue
            hi, ch = c & 0xF0, c & 0x0F
            n1 = 1 if hi in (0xC0, 0xD0) else 2
            # data bytes: if we used running status, the first data byte is at q (not consumed yet)
            a = d[q]
            b = d[q + 1] if n1 == 2 else 0
            q += n1
            if hi == 0x90 and b > 0:
                trk.events.append(MidiEvent(tick, "on", ch, a, b, order=order))
            elif hi == 0x80 or (hi == 0x90 and b == 0):
                trk.events.append(MidiEvent(tick, "off", ch, a, b, order=order))
            elif hi == 0xB0:
                trk.events.append(MidiEvent(tick, "cc", ch, a, b, order=order))
            elif hi == 0xC0:
                trk.events.append(MidiEvent(tick, "prog", ch, a, order=order))
            elif hi == 0xE0:
                trk.events.append(MidiEvent(tick, "pb", ch, (b << 7 | a) - 8192, order=order))
        tracks.append(trk)
    return MidiFile(fmt, div, tracks, tempo)


# --------------------------------------------------------------------------------------------
# Notes with levels (velocity x CC7 x CC11 at note-on; channel state is global across tracks)
# --------------------------------------------------------------------------------------------

@dataclass
class Note:
    start: float         # seconds (MIDI time, later mapped to video time)
    end: float
    pitch: int
    vel: int
    amp: float           # linear amplitude 0..1 from vel/CC7/CC11 (GM 40*log10 curve)
    track: int
    ch: int


def extract_notes(m: MidiFile):
    """All notes of all tracks with an amplitude taken from velocity and CC7/CC11 (GM curve:
    gain_dB = 40*log10(vel/127 * cc7/127 * cc11/127)). Returns list[Note]."""
    t2s = m.tick_to_sec_fn()
    allev = []
    for t in m.tracks:
        for e in t.events:
            pri = 0 if e.kind in ("cc", "prog", "tempo") else (1 if e.kind == "off" else 2)
            allev.append((e.tick, pri, t.index, e.order, e))
    allev.sort(key=lambda x: x[:4])
    cc7 = [100] * 16
    cc11 = [127] * 16
    open_ = {}
    notes = []
    for tick, _, ti, _, e in allev:
        if e.kind == "cc":
            if e.a == 7:
                cc7[e.ch] = e.b
            elif e.a == 11:
                cc11[e.ch] = e.b
            elif e.a in (120, 123):          # all sound / notes off
                for k in [k for k in open_ if k[1] == e.ch]:
                    s, v, a = open_.pop(k)
                    notes.append((s, tick, k[2], v, a, k[0], k[1]))
        elif e.kind == "on":
            k = (ti, e.ch, e.a)
            if k in open_:                    # re-strike without note-off: close the old one
                s, v, a = open_.pop(k)
                notes.append((s, tick, e.a, v, a, ti, e.ch))
            g = (e.b / 127.0) * (cc7[e.ch] / 127.0) * (cc11[e.ch] / 127.0)
            open_[k] = (tick, e.b, g * g)
        elif e.kind == "off":
            k = (ti, e.ch, e.a)
            if k in open_:
                s, v, a = open_.pop(k)
                notes.append((s, tick, e.a, v, a, ti, e.ch))
    last = max((x[0] for x in allev), default=0)
    for k, (s, v, a) in open_.items():
        notes.append((s, max(last, s + m.division // 4), k[2], v, a, k[0], k[1]))
    if not notes:
        return []
    arr = np.array([(n[0], n[1]) for n in notes], dtype=np.float64)
    ts, te = t2s(arr[:, 0]), t2s(arr[:, 1])
    out = [Note(float(ts[i]), float(te[i]), n[2], n[3], n[4], n[5], n[6]) for i, n in enumerate(notes)]
    out.sort(key=lambda n: (n.start, n.track, n.pitch))
    return out


# --------------------------------------------------------------------------------------------
# Audio I/O and features
# --------------------------------------------------------------------------------------------

SR = 24000             # analysis / preview sample rate
FPS = 200              # onset-feature frame rate (5 ms hop)


def load_audio(path: str, sr: int = SR) -> np.ndarray:
    """Decode the video's audio track to mono float32 via ffmpeg."""
    cmd = [FFMPEG, "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"]
    raw = subprocess.run(cmd, check=True, stdout=subprocess.PIPE).stdout
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def _stft_mag(x: np.ndarray, sr: int, hop: int, nfft: int = 1024):
    pad = np.concatenate([np.zeros(nfft // 2, np.float32), x, np.zeros(nfft, np.float32)])
    nfr = (len(x)) // hop + 1
    idx = np.arange(nfft)[None, :] + hop * np.arange(nfr)[:, None]
    win = np.hanning(nfft).astype(np.float32)
    out = np.empty((nfr, nfft // 2 + 1), np.float32)
    for i in range(0, nfr, 4096):                 # chunked to bound memory
        fr = pad[idx[i:i + 4096]] * win
        out[i:i + 4096] = np.abs(np.fft.rfft(fr, axis=1))
    return out, np.fft.rfftfreq(nfft, 1.0 / sr)


def _smooth(x: np.ndarray, sigma: float) -> np.ndarray:
    if sigma <= 0:
        return x
    r = int(math.ceil(sigma * 3))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    k /= k.sum()
    return np.convolve(x, k, mode="same")


def _moving_avg(x: np.ndarray, n: int) -> np.ndarray:
    n = max(1, int(n))
    c = np.cumsum(np.concatenate([[0.0], x]))
    lo = np.clip(np.arange(len(x)) - n // 2, 0, len(x))
    hi = np.clip(np.arange(len(x)) + n // 2 + 1, 0, len(x))
    return (c[hi] - c[lo]) / np.maximum(hi - lo, 1)


def audio_features(x: np.ndarray, sr: int = SR, fps: int = FPS):
    """Onset strength (log-band spectral flux, detrended) at `fps`, RMS energy and chroma at 10 Hz."""
    hop = sr // fps
    mag, freqs = _stft_mag(x, sr, hop)
    # ~48 log-spaced bands 60 Hz .. 10 kHz
    edges = np.geomspace(60, min(10000, sr / 2 - 1), 49)
    bi = np.digitize(freqs, edges) - 1
    bands = np.zeros((mag.shape[0], 48), np.float32)
    for b in range(48):
        sel = bi == b
        if sel.any():
            bands[:, b] = mag[:, sel].mean(axis=1)
    lb = np.log1p(1000.0 * bands / (bands.max() + 1e-9))
    flux = np.maximum(np.diff(lb, axis=0, prepend=lb[:1]), 0).sum(axis=1)
    flux = flux - _moving_avg(flux, fps // 2)
    onset = np.maximum(flux, 0)
    onset /= (np.percentile(onset, 99) + 1e-9)
    # energy at 10 Hz
    e = (mag ** 2).sum(axis=1)
    step = fps // 10
    n10 = len(e) // step
    energy = np.sqrt(e[:n10 * step].reshape(n10, step).mean(axis=1))
    # chroma at 10 Hz from 100 Hz .. 2.5 kHz
    sel = (freqs >= 100) & (freqs <= 2500)
    pc = (np.round(12 * np.log2(freqs[sel] / 440.0)) + 9) % 12
    P = np.zeros((sel.sum(), 12), np.float32)
    P[np.arange(sel.sum()), pc.astype(int)] = 1
    ch = (mag[:, sel] ** 2) @ P
    ch = ch[:n10 * step].reshape(n10, step, 12).mean(axis=1)
    ch = np.sqrt(ch)
    ch /= (np.linalg.norm(ch, axis=1, keepdims=True) + 1e-9)
    return {"onset": onset.astype(np.float32), "energy": energy, "chroma": ch, "fps": fps}


def midi_onset_impulses(notes, drum_weight: float = 1.5):
    """(times, weights) of MIDI note onsets for correlation with the audio onset envelope."""
    t = np.array([n.start for n in notes])
    w = np.array([(n.vel / 127.0) * (drum_weight if n.ch == 9 else 1.0) for n in notes])
    # collapse simultaneous onsets (chords / doublings) so they do not dominate: sqrt of summed weight
    key = np.round(t * 1000).astype(np.int64)
    uk, inv = np.unique(key, return_inverse=True)
    ws = np.zeros(len(uk))
    np.add.at(ws, inv, w)
    return uk / 1000.0, np.sqrt(ws)


def render_impulses(times, weights, n: int, fps: int, sigma_frames: float = 1.5):
    out = np.zeros(n)
    idx = np.round(np.asarray(times) * fps).astype(np.int64)
    ok = (idx >= 0) & (idx < n)
    np.add.at(out, idx[ok], np.asarray(weights)[ok])
    return _smooth(out, sigma_frames)


def midi_chroma(notes, n10: int, tmap=None):
    """10 Hz chroma of the sounding melodic notes (optionally through a time map)."""
    C = np.zeros((n10, 12))
    for nt in notes:
        if nt.ch == 9:
            continue
        s, e = (nt.start, nt.end) if tmap is None else (float(tmap(nt.start)), float(tmap(nt.end)))
        a, b = int(s * 10), max(int(s * 10) + 1, int(math.ceil(e * 10)))
        a, b = max(a, 0), min(b, n10)
        if a < b:
            C[a:b, nt.pitch % 12] += math.sqrt(nt.amp) + 0.05
    C /= (np.linalg.norm(C, axis=1, keepdims=True) + 1e-9)
    return C


# --------------------------------------------------------------------------------------------
# Alignment: MIDI seconds -> video seconds
# --------------------------------------------------------------------------------------------

class TimeMap:
    """Piecewise-linear monotonic map from MIDI seconds to video seconds."""

    def __init__(self, offset: float, scale: float, knots_m=None, knots_d=None):
        self.offset, self.scale = float(offset), float(scale)
        self.km = np.asarray(knots_m if knots_m is not None else [0.0], dtype=np.float64)
        self.kd = np.asarray(knots_d if knots_d is not None else [0.0], dtype=np.float64)

    def __call__(self, t):
        t = np.asarray(t, dtype=np.float64)
        lin = self.offset + self.scale * t
        return lin + np.interp(lin, self.km, self.kd)       # correction indexed by linear video time

    def describe(self):
        return {"offset_ms": round(self.offset * 1000, 1), "scale": round(self.scale, 6),
                "knots": [[round(float(a), 2), round(float(b) * 1000, 1)] for a, b in zip(self.km, self.kd)]}


def _chroma_midi_time(notes, fs: int = 100):
    """Chroma of the MIDI in MIDI time at `fs` Hz (for fast resampling during the coarse search)."""
    end = max(n.end for n in notes) + 1
    n = int(end * fs) + 1
    C = np.zeros((n, 12))
    for nt in notes:
        if nt.ch == 9:
            continue
        a, b = int(nt.start * fs), max(int(nt.start * fs) + 1, int(nt.end * fs))
        C[a:b, nt.pitch % 12] += math.sqrt(nt.amp) + 0.05
    return C, fs


def _coarse_search(Fv, notes, scales, offsets):
    """Chroma-similarity grid search. Returns (score, scale, offset) sorted best first and the grid."""
    Cm, fs = _chroma_midi_time(notes)
    cv = Fv["chroma"]
    n10 = len(cv)
    tv = np.arange(n10) / 10.0 + 0.05
    grid = np.zeros((len(scales), len(offsets)))
    for i, s in enumerate(scales):
        for j, o in enumerate(offsets):
            tm = (tv - o) / s
            k = np.round(tm * fs).astype(np.int64)
            ok = (k >= 0) & (k < len(Cm))
            M = np.zeros((n10, 12))
            M[ok] = Cm[k[ok]]
            M /= (np.linalg.norm(M, axis=1, keepdims=True) + 1e-9)
            grid[i, j] = (M * cv).sum() / n10
    i, j = np.unravel_index(np.argmax(grid), grid.shape)
    return float(grid[i, j]), float(scales[i]), float(offsets[j]), grid


def _onset_search(A, T, W, fps, scales, o_center, o_halfwidth):
    n = len(A)
    Af = np.fft.rfft(A, 2 * n)
    lags = np.concatenate([np.arange(0, n), np.arange(-n, 0)]) / fps
    sel = np.abs(lags - o_center) <= o_halfwidth
    best = (-1.0, 1.0, 0.0)
    nA = np.linalg.norm(A) + 1e-9
    for s in scales:
        M = render_impulses(T * s, W, n, fps)
        c = np.fft.irfft(Af * np.conj(np.fft.rfft(M, 2 * n)), 2 * n)[sel] / (np.linalg.norm(M) * nA + 1e-9)
        k = int(np.argmax(c))
        if c[k] > best[0]:
            best = (float(c[k]), float(s), float(lags[sel][k]))
    return best


def _local_lag(A, T, W, fps, tmap, t0, t1, max_lag=0.15):
    """Lag (s) of the audio relative to the mapped MIDI onsets inside [t0, t1) of video time,
    by direct correlation with parabolic peak interpolation. Returns (lag, confidence, n_onsets)."""
    n = len(A)
    tv = tmap(T)
    sub = (tv >= t0) & (tv < t1)
    if sub.sum() < 8:
        return None
    M = render_impulses(tv[sub], W[sub], n, fps)
    a0, a1 = max(0, int(t0 * fps)), min(n, int(t1 * fps))
    L = int(max_lag * fps)
    seg = M[a0:a1]
    lags = np.arange(-L, L + 1)
    c = np.array([np.dot(seg, A[a0 + l:a1 + l]) if 0 <= a0 + l and a1 + l <= n else 0.0 for l in lags])
    k = int(np.argmax(c))
    frac = 0.0
    if 0 < k < len(c) - 1:
        den = c[k - 1] - 2 * c[k] + c[k + 1]
        if den < 0:
            frac = 0.5 * (c[k - 1] - c[k + 1]) / den
    conf = (c[k] - np.median(c)) / (np.std(c) + 1e-9)
    return (lags[k] + frac) / fps, float(conf), int(sub.sum())


def align_midi(audio_x, notes, midi_offset_ms=None, midi_scale=None, mode="auto", win=20.0, hop=5.0, log=print):
    """Find the MIDI->video time map. mode: 'auto' (global search + piecewise refinement),
    'linear' (global only), 'none' (identity, or the given offset/scale)."""
    Fv = audio_features(audio_x)
    A = Fv["onset"].astype(np.float64)
    fps = Fv["fps"]
    T, W = midi_onset_impulses(notes)
    rep = {}
    if mode == "none" or (midi_offset_ms is not None and midi_scale is not None):
        off = (midi_offset_ms or 0.0) / 1000.0
        sc = midi_scale or 1.0
        rep["method"] = "manual" if mode != "none" else "none"
    else:
        scales = np.array([midi_scale]) if midi_scale is not None else np.arange(0.95, 1.05001, 0.002)
        if midi_offset_ms is not None:
            offsets = np.array([midi_offset_ms / 1000.0])
        else:
            offsets = np.arange(-30.0, 30.0001, 0.2)
        cs, s0, o0, grid = _coarse_search(Fv, notes, scales, offsets)
        rep["coarse"] = {"chroma_score": round(cs, 4), "scale": round(s0, 4), "offset_s": round(o0, 2)}
        log(f"  coarse (chroma) : scale {s0:.4f} offset {o0:+.2f} s (score {cs:.3f})")
        fs = np.array([midi_scale]) if midi_scale is not None else np.arange(s0 - 0.004, s0 + 0.00401, 0.0001)
        oc, ow = (o0, 0.6) if midi_offset_ms is None else (midi_offset_ms / 1000.0, 0.0)
        sc_score, sc, off = _onset_search(A, T, W, fps, fs, oc, ow)
        rep["fine"] = {"onset_score": round(sc_score, 4), "scale": round(sc, 5), "offset_ms": round(off * 1000, 1)}
        log(f"  fine (onsets)   : scale {sc:.5f} offset {off * 1000:+.1f} ms (score {sc_score:.3f})")
        rep["method"] = "chroma+onset xcorr"
    tmap = TimeMap(off, sc)
    # piecewise-linear refinement from windowed local lags
    if mode == "auto":
        dur = len(A) / fps
        cs_, lags, confs = [], [], []
        c = win / 2
        while c < dur - 1:
            r = _local_lag(A, T, W, fps, tmap, c - win / 2, c + win / 2)
            if r is not None:
                cs_.append(c)
                lags.append(r[0])
                confs.append(r[1])
            c += hop
        if len(cs_) >= 3:
            lags = np.array(lags)
            confs = np.array(confs)
            # robust smoothing: median of 3, low-confidence windows replaced by neighbours, then [1 2 1]
            med = np.array([np.median(lags[max(0, i - 1):i + 2]) for i in range(len(lags))])
            good = confs >= 3.0
            if good.sum() >= 2:
                med = np.interp(np.arange(len(med)), np.flatnonzero(good), med[good])
            sm = np.convolve(np.pad(med, 1, mode="edge"), [0.25, 0.5, 0.25], mode="valid")
            tmap = TimeMap(off, sc, cs_, sm)
            rep["refine"] = {"window_s": win, "hop_s": hop,
                             "raw_lag_ms": [round(float(x) * 1000, 1) for x in lags],
                             "confidence": [round(float(x), 1) for x in confs]}
    # residual per 30 s segment after the final map
    dur = len(A) / fps
    resid = []
    for s0_ in np.arange(0, dur, 30.0):
        r = _local_lag(A, T, W, fps, tmap, s0_, min(dur, s0_ + 30.0), max_lag=0.1)
        if r is not None:
            resid.append({"segment_s": [int(s0_), int(min(dur, s0_ + 30))], "residual_ms": round(r[0] * 1000, 1),
                          "confidence": round(r[1], 1), "onsets": r[2]})
    rep["residual"] = resid
    rep["map"] = tmap.describe()
    return tmap, rep, Fv
