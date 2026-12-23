#!/usr/bin/env python3
"""Several instruments at once from the radio's ONE audible sine generator (Tone1), by complex-envelope synthesis.

Any sum of partials  Z(t) = sum A_i(t) * exp(j*theta_i(t))  equals ONE sine with amplitude |Z| and phase arg Z. The firmware
(BATS3 stream) sets pitch and amplitude of the generator 2000 times a second, so writing |Z| and the phase advance of Z per tick
makes the generator play the whole sum: melody, riff, chords, bass partials and drums simultaneously, not interleaved.

Limits: at each moment everything must lie within about +-700 Hz of a common centre (the tick rate is 2 kHz; a partial at offset
d from the centre gets an image at d -+ 2000 Hz, about 20*log10(d/(2000-d)) dB below it: -20 dB at 180 Hz, -12 dB at 400 Hz,
-7 dB at 620 Hz, landing around 2-3.5 kHz where the speaker is LOUD). |Z| <= 127 is a hard ceiling shared by all parts.

Mixer usage (times in ms from video start, amplitudes in gain units 0..127 AFTER the speaker EQ is applied for you):
    m = Mixer(n_ms)
    m.partial(t0_ms, hz, amp, eq=True)      # hz, amp: arrays at 2 kHz (or scalar hz with an amp array); own phase, runs independently
    m.noise(t0_ms, center_hz, amp, bw=900)  # band-limited noise burst (claps, hats, crashes)
    st = m.finish()                         # -> Stream3 (limited, legal)
    pack3(st) -> bytes for the image; render3(st) -> 48 kHz waveform of the chip; radio(x) -> as the measured radio sounds
Measured facts (phone recording of player v2.0, docs/RADIO-SOUND.md): Tone2 is silent; pitch steps are accurate; amplitude is linear in the gain."""
import os
import struct
import sys
from dataclasses import dataclass

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import song as T  # noqa: E402

FS = 2000                    # ticks per second
MAGIC3 = 0x33544142          # "BAT3"
WPH = T.WORD_PER_HZ
GMAX = 127

# Response at the phone, dB rel. to ~831 Hz. *_V1 = first estimate, with which the mix was balanced by ear.
# RESP_* = refined model (docs/RADIO-SOUND.md); the 900-1260 Hz hole is believed only half (it may be the phone's position).
RESP_HZ_V1 = [200, 269, 302, 339, 381, 427, 480, 555, 620, 700, 745, 831, 900, 1000, 1100, 1175, 1300, 1480, 1700, 1912, 2150, 2408, 2703, 3033, 3403, 3819, 4286, 4810, 5397, 6057, 6797, 9000]
RESP_DB_V1 = [-34, -21, -18, -15, -9, -4, 0, 5, 9, 9, 3, 0, -8, -11, -9, -3, -1, 0, 2, 5, 6, 6, 9, 6, 8, 10, 10, 6, 3, -1, -11, -25]
RESP_HZ = [200, 250, 300, 340, 380, 430, 480, 550, 620, 690, 745, 790, 831, 880, 930, 980, 1030, 1080, 1130, 1180, 1240, 1320, 1480, 1700, 1900, 2150, 2400, 2700, 3000, 3400, 3800, 4200, 4700, 5200, 5800, 6400, 7000, 8000]
RESP_DB = [-34.0, -24.2, -18.2, -10.3, -5.6, -1.8, 1.0, 4.0, 5.6, 5.5, 4.1, 2.2, 0.0, -2.9, -7.4, -9.9, -12.6, -13.7, -9.6, -4.9, -2.6, -1.0, 0.8, 2.1, 4.8, 6.5, 7.1, 11.2, 5.3, 6.0, 10.2, 11.8, 3.3, -3.0, -8.2, -15.3, -29.1, -38.8]

# The chip's amplitude is (gain + GAIN_OFFSET) / 127 while the generator is on, not gain / 127: volume 0 still sounds (that was the
# constant beep of firmware v1.1). finish() sends gain = amplitude - GAIN_OFFSET, render3() models it. Best fit 16..18.
GAIN_OFFSET = 16
# Switching the generator on or off (gain 0 <-> gain > 0) is a loud click (docs/RADIO-SOUND.md). So it stays on for the whole song: a rest is
# IDLE_WORD (30 Hz, which this speaker cannot reproduce) at gain 1, never gain 0.
IDLE_WORD = 312


def resp_db(hz):
    return np.interp(np.log(np.maximum(np.asarray(hz, float), 50.0)), np.log(RESP_HZ), RESP_DB)


def resp_v1_db(hz):
    return np.interp(np.log(np.maximum(np.asarray(hz, float), 50.0)), np.log(RESP_HZ_V1), RESP_DB_V1)


def eq_db(hz, cut=9.0, boost=5.0):
    """EQ per partial. First term = the EQ with which the mix was balanced; second term makes the real radio (refined model) sound like
    that preview (made with the first estimate), limited to +-5 dB; never more than +6 dB in total (the hole may not be the radio's)."""
    return np.minimum(np.clip(-resp_v1_db(hz), -cut, boost) + np.clip(resp_v1_db(hz) - resp_db(hz), -5.0, 5.0), 6.0)


@dataclass
class Stream3:
    word: np.ndarray         # uint16 tone words (multiples of 8)
    gain: np.ndarray         # uint8 0..127

    def __len__(self):
        return len(self.word)


class Mixer:
    def __init__(self, n_ms, seed=1):
        self.n = int(n_ms) * FS // 1000
        self.z = np.zeros(self.n + 1, complex)      # at the tick borders
        self.zm = np.zeros(self.n, complex)         # at the tick centres
        self.w = np.zeros(self.n)                   # sum A^2
        self.wf = np.zeros(self.n)                  # sum A^2 f
        self.rng = np.random.default_rng(seed)

    def _add(self, k, f, a, ph0):
        th = ph0 + 2 * np.pi / FS * np.concatenate([[0.0], np.cumsum(f)])
        ab = np.concatenate([[a[0]], (a[1:] + a[:-1]) / 2, [a[-1]]])
        self.z[k:k + len(f) + 1][:len(f)] += (ab * np.exp(1j * th))[:-1]
        self.z[k + len(f)] += (ab * np.exp(1j * th))[-1] if a[-1] < 1.5 else 0.0
        self.zm[k:k + len(f)] += a * np.exp(1j * (th[:-1] + th[1:]) / 2)
        self.w[k:k + len(f)] += a * a
        self.wf[k:k + len(f)] += a * a * f

    def partial(self, t0_ms, hz, amp, eq=True, phase=None):
        """One sine. amp must start and end near 0 (use ramps >= 2 ms), otherwise it clicks."""
        amp = np.atleast_1d(np.asarray(amp, float))
        f = np.broadcast_to(np.asarray(hz, float), amp.shape).copy()
        k = int(round(t0_ms * FS / 1000))
        if k < 0:
            f, amp, k = f[-k:], amp[-k:], 0
        m = min(len(amp), self.n - k)
        if m <= 0:
            return
        f, amp = f[:m], amp[:m]
        a = amp * 10 ** (eq_db(f) / 20) if eq else amp
        self._add(k, f, a, self.rng.uniform(0, 2 * np.pi) if phase is None else phase)

    def noise(self, t0_ms, center_hz, amp, bw=900.0):
        """Gaussian noise of bandwidth ~bw around center_hz with envelope amp (peak-ish level, no EQ)."""
        amp = np.atleast_1d(np.asarray(amp, float))
        k = int(round(t0_ms * FS / 1000))
        m = min(len(amp), self.n - k)
        if k < 0 or m <= 0:
            return
        amp = amp[:m]
        c = np.broadcast_to(np.asarray(center_hz, float), amp.shape)
        L = 2 * m + 64
        x = self.rng.normal(size=L) + 1j * self.rng.normal(size=L)                    # at 2*FS: borders and centres
        X = np.fft.fft(x)
        X[np.abs(np.fft.fftfreq(L, 0.5 / FS)) > bw / 2] = 0
        x = np.fft.ifft(X)
        x /= np.sqrt(np.mean(np.abs(x) ** 2)) + 1e-12
        th = 2 * np.pi / FS * np.concatenate([[0.0], np.cumsum(c)])
        ab = np.concatenate([[amp[0]], (amp[1:] + amp[:-1]) / 2, [amp[-1]]])
        self.z[k:k + m + 1] += 0.7 * ab * x[0:2 * m + 1:2] * np.exp(1j * th)
        self.zm[k:k + m] += 0.7 * amp * x[1:2 * m + 1:2] * np.exp(1j * (th[:-1] + th[1:]) / 2)
        self.w[k:k + m] += (0.7 * amp) ** 2
        self.wf[k:k + m] += (0.7 * amp) ** 2 * c

    def finish(self, ceiling=126.0, smooth_ms=6.0) -> Stream3:
        """Centre track, limiter (look-ahead, only pulls down where the sum exceeds the ceiling), quantisation with phase tracking."""
        def box(x, ms):
            r = max(1, int(ms * FS / 1000))
            c = np.cumsum(np.concatenate([[0.0], x]))
            i = np.arange(len(x))
            lo, hi = np.clip(i - r, 0, len(x)), np.clip(i + r + 1, 0, len(x))
            return (c[hi] - c[lo]) / (hi - lo)
        fc = box(self.wf, smooth_ms) / (box(self.w, smooth_ms) + 1e-9)
        a = np.abs(self.zm)
        need = np.minimum(1.0, ceiling / np.maximum(a, 1e-9))
        r = int(8 * FS / 1000)
        lo = need.copy()
        for s in range(1, r + 1):                   # running minimum +-8 ms, then smoothing: no pumping clicks
            lo[s:] = np.minimum(lo[s:], need[:-s])
            lo[:-s] = np.minimum(lo[:-s], need[s:])
        self.limited = float((need < 1).mean())
        a = a * box(lo, 8.0)
        g = np.clip(np.round(a - GAIN_OFFSET), 1, GMAX).astype(int)
        rest = box(self.w, 1.0) < 0.25              # no part sounding: idle tone instead of switching the generator off. (Not |Z| < 1:
        #                                             a chord's sum crosses zero all the time; idling there loses the phase.)
        word = np.zeros(self.n, np.int64)
        ang = np.angle(self.z)
        phase, on = 0.0, False                      # phase the chip has actually reached
        two = 2 * np.pi
        for k in range(self.n):
            if rest[k]:
                on = False
                word[k], g[k] = IDLE_WORD, 1
                continue
            if not on:
                phase, on = ang[k], True
            base = two * fc[k] / FS
            d = ang[k + 1] - phase - base
            d -= two * round(d / two)
            f = min(max(fc[k] + d * FS / two, 62.0), 6300.0)
            q = int(round(f * WPH / 8.0))
            word[k] = q << 3
            phase += two * (q * 8 / WPH) / FS
        return Stream3(word.astype(np.uint16), g.astype(np.uint8))


# ------------------------------------------------------------------ format, simulation
def pack3(st: Stream3, interp=False) -> bytes:
    """interp: header flag bit 0 = the firmware interpolates the gain at 4 kHz (as render3(st, interp=True))."""
    v = (st.word.astype(np.int64) >> 3) | st.gain.astype(np.int64) << 13
    if len(v) & 1:
        v = np.append(v, 0)
    q = v[0::2] | v[1::2] << 20
    data = np.stack([(q >> (8 * i)) & 255 for i in range(5)], 1).astype(np.uint8).tobytes()
    return struct.pack("<IHHII", MAGIC3, FS, 1 if interp else 0, len(st), len(data)) + data


def unpack3(b: bytes) -> Stream3:
    magic, hz, _, n, ln = struct.unpack_from("<IHHII", b, 0)
    if magic != MAGIC3 or hz != FS:
        raise ValueError("not a BATS3 stream")
    d = np.frombuffer(b, np.uint8, ln, 16).reshape(-1, 5).astype(np.int64)
    q = sum(d[:, i] << (8 * i) for i in range(5))
    v = np.stack([q & 0xFFFFF, q >> 20], 1).reshape(-1)[:n]
    return Stream3(((v & 0x1FFF) << 3).astype(np.uint16), (v >> 13).astype(np.uint8))


def check3(st: Stream3):
    e = []
    if (st.gain == 0).any() or (st.word == 0).any():
        e.append(f"generator switched off {int((np.diff((st.gain > 0).astype(int)) != 0).sum())} times (each is a click): use IDLE_WORD, gain 1")
    if (st.word & 7).any() or st.gain.max(initial=0) > 127:
        e.append("not representable")
    if st.gain[-1] > 1 or st.word[-1] != IDLE_WORD:
        e.append("does not end in the idle state")
    return e


GAIN_INTERP = False          # default of render3(interp=...)


def render3(st: Stream3, sr=T.OUT_SR, interp=None) -> np.ndarray:
    """Exactly what the chip puts out: one phase-continuous sine, pitch stepped at 2 kHz, gain stepped at 2 kHz, or with
    interp (default GAIN_INTERP) at 4 kHz as the firmware option does: first half of tick k (3g[k]+g[k-1]+2)>>2, second half
    (3g[k]+g[k+1]+2)>>2, never 0 while g[k] > 0, 0 while g[k] = 0."""
    k = sr // FS
    ph = np.cumsum(np.repeat(st.word / WPH, k)) * (2 * np.pi / sr)
    g = st.gain.astype(int)
    if GAIN_INTERP if interp is None else interp:
        a = (3 * g + np.concatenate([[0], g[:-1]]) + 2) >> 2
        b = (3 * g + np.concatenate([g[1:], [0]]) + 2) >> 2
        h = np.where(np.repeat(g, 2) == 0, 0, np.maximum(np.stack([a, b], 1).reshape(-1), 1))
        return np.sin(ph) * np.repeat(np.where(h > 0, h + GAIN_OFFSET, 0) / 127.0, k // 2)
    return np.sin(ph) * np.repeat(np.where(g > 0, g + GAIN_OFFSET, 0) / 127.0, k)


def radio(x, sr=T.OUT_SR):
    """Through the measured response of the author's radio (docs/RADIO-SOUND.md)."""
    return T._filt(x, sr, resp_db)


def heard(x, sr=T.OUT_SR):
    """Measured response + A-weighting: for loudness numbers."""
    return T._filt(x, sr, lambda f: resp_db(f) + T.a_weight_db(f))


def _self_test(levels, verbose=True):
    """Three simultaneous notes at the given amplitudes; returns (worst level error dB, strongest unwanted partial dB rel. to note 1)."""
    m = Mixer(2000)
    e = lambda ms, a: a * np.minimum(1, np.minimum(np.arange(ms * 2) / 8, (ms * 2 - np.arange(ms * 2)) / 16))
    fs = (622.25, 830.6, 932.3)
    for f, a in zip(fs, levels):
        m.partial(100, f, e(1500, a), eq=False)
    m.noise(1700, 2000, e(60, 80))
    s = m.finish()
    assert not check3(s), check3(s)
    u = unpack3(pack3(s))
    assert (u.word == s.word).all() and (u.gain == s.gain).all()
    x = render3(s)[int(.4 * 48000):int(1.4 * 48000)]
    S = np.abs(np.fft.rfft(x * np.hanning(len(x)))) * 4 / len(x) * 127
    fr = np.fft.rfftfreq(len(x), 1 / 48000)
    err = [20 * np.log10(S[np.abs(fr - f) < 4].max() / a) for f, a in zip(fs, levels)]
    for f in fs:
        S[np.abs(fr - f) < 8] = 0
    un = 20 * np.log10(S.max() / levels[0])
    if verbose:
        print("notes", levels, "level errors dB", " ".join("%+.1f" % v for v in err), "| strongest unwanted %.1f dB at %.0f Hz" % (un, fr[S.argmax()]))
    return max(map(abs, err)), un


if __name__ == "__main__":
    # The chip's minimum amplitude (GAIN_OFFSET + 1) fills the envelope's zeros: soft or equally loud notes lose accuracy, so keep the
    # mix loud and one part (the melody) clearly the strongest.
    _self_test((20, 14, 10))
    _self_test((40, 28, 20))
    a = _self_test((62, 43, 31))
    b = _self_test((74, 34, 24))
    assert a[0] < 1.4 and b[0] < 1.4 and b[1] < -25
    print("polysynth self test OK")
