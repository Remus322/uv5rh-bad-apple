#!/usr/bin/env python3
"""Objective checks of tools/arrange.py, all on render3() output through the measured response of the radio.

    python test/music/check_music.py --video VIDEO --midi MIDI [--quick] [--plots DIR]        (--quick: no solos)
"""
import argparse
import os
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path[:0] = [os.path.join(ROOT, "tools"), HERE]
import song as T  # noqa: E402
import polysynth as P  # noqa: E402
import arrange as B  # noqa: E402

SR = T.OUT_SR
db = lambda p: 10 * np.log10(np.maximum(p, 1e-12))


def solo(args):
    layers, mix, interp = args
    if len(layers) < 4:                                         # clean solo: the chip's minimum amplitude would inflate a quiet one
        P.GAIN_OFFSET = 0
    st = B.build(T.load_song(), layers, mix)
    return P.heard(P.render3(st, interp=interp)).astype(np.float32)


def env(x, ms=5):
    h = SR * ms // 1000
    n = len(x) // h
    return (x[:n * h].reshape(n, h).astype(float) ** 2).mean(1)


def melody(x, song, log=print, tol=30):
    mel = sorted(song.by_track("Saxophone"), key=lambda n: n.on)
    c, lev, marg = [], {}, []
    for i, n in enumerate(mel):
        a, b = song.ms(n.bar, round(n.slot)) + 30, min(n.off, mel[i + 1].on if i + 1 < len(mel) else n.off) - 14
        s = x[int(a * 48):int(b * 48)]
        X = np.abs(np.fft.rfft(s * np.hanning(len(s)), 1 << 17)) ** 2
        fr = np.arange(len(X)) * SR / (1 << 17)
        want = float(T.hz_of_note(n.pitch + 12))
        w = (fr > want * 0.94) & (fr < want * 1.06)
        k = np.flatnonzero(w)[np.argmax(X[w])]
        c.append(1200 * np.log2(fr[k] / want))
        lev.setdefault(n.pitch + 12, []).append(db(np.mean(s ** 2)))
        far = np.abs(1200 * np.log2(np.maximum(fr, 1) / want)) > 110
        marg.append(db(X[k]) - db(X[far].max()))
    c, marg = np.array(c), np.array(marg)
    bad = int((np.abs(c) > tol).sum())
    log(f"melody: {len(c)} notes, {bad} outside {tol} cents, |error| median {np.median(abs(c)):.1f}, 95% {np.percentile(abs(c), 95):.1f}, max {abs(c).max():.1f}; "
        f"melody partial above the strongest other partial (as heard): median {np.median(marg):.1f} dB, 10% {np.percentile(marg, 10):.1f}, below 0 for {100 * np.mean(marg < 0):.0f}% of the notes")
    return bad, lev


def images(x, song):
    """Strongest line above 1.9 kHz under every melody note, dB re the melody partial, as heard (mix without drums)."""
    mel = sorted(song.by_track("Saxophone"), key=lambda n: n.on)
    out = {}
    for n in mel:
        a, b = song.ms(n.bar, round(n.slot)) + 30, n.off - 14
        s = x[int(a * 48):int(b * 48)]
        X = np.abs(np.fft.rfft(s * np.hanning(len(s)), 1 << 16)) ** 2
        fr = np.arange(len(X)) * SR / (1 << 16)
        want = float(T.hz_of_note(n.pitch + 12))
        out.setdefault(n.pitch + 12, []).append(db(X[fr > 1900].max()) - db(X[(fr > want * 0.94) & (fr < want * 1.06)].max()))
    return out


def images_free(x, song, bars):
    """The same without a melody: strongest line above 1.9 kHz re the strongest partial, in 90 ms windows on every 16th."""
    out = []
    for bar in bars:
        for sl in range(16):
            s = x[int((song.ms(bar, sl) + 12) * 48):int((song.ms(bar, sl) + 102) * 48)]
            X = np.abs(np.fft.rfft(s * np.hanning(len(s)), 1 << 15)) ** 2
            fr = np.arange(len(X)) * SR / (1 << 15)
            if X.max() > 1e-3:
                k = np.argmax(np.where(fr > 1900, X, 0))
                out.append((db(X[k]) - db(X[fr < 1900].max()), fr[k], bar, sl))
    return out


def roughness(x, a, b, win=0.5):
    """Envelope modulation at 20..200 Hz inside ear-width bands (peak weight at 70 Hz) of a waveform that is already 'as heard'."""
    sr = 16000
    s = T._filt(x[int(a * 48):int(b * 48)], SR, lambda f: -60.0 * (f > 7600))[::3]
    n = len(s)
    nf = 1 << int(np.ceil(np.log2(n + 1000)))
    X, f = np.fft.rfft(s, nf), np.fft.rfftfreq(nf, 1 / sr)
    erb = lambda c: 24.7 * (4.37 * c / 1000 + 1)
    cs = [250.0]
    while cs[-1] < 5200:
        cs.append(cs[-1] + erb(cs[-1]))
    nw = int(win * sr)
    m = n // nw
    fm = np.fft.rfftfreq(nw, 1 / sr)
    wm = np.where((fm > 20) & (fm < 200), (fm / 70) * np.exp(1 - fm / 70), 0)
    tot, rough = np.zeros(m), np.zeros(m)
    for c in cs:
        H = np.exp(-0.5 * ((f - c) / (erb(c) * 0.5)) ** 2)
        e = np.abs(np.fft.ifft(np.concatenate([X * H * 2, np.zeros(nf - len(X))]))[:m * nw]).reshape(m, nw)
        dc = e.mean(1) + 1e-9
        E = np.fft.rfft(e - dc[:, None], axis=1) / nw * 2
        rough += (np.abs(E * wm) ** 2).sum(1)
        tot += dc ** 2
    return np.sqrt(rough / (tot + 1e-12))


def spectrum(x, a, b):
    s = x[int(a * 48):int(b * 48)]
    X = np.abs(np.fft.rfft(s)) ** 2
    fr = np.fft.rfftfreq(len(s), 1 / SR)
    return [db(X[(fr >= p) & (fr < q)].sum() / X.sum()) for p, q in ((0, 520), (520, 780), (780, 1150), (1150, 1700), (1700, 2300), (2300, 3500), (3500, 24000))]


SECT = [("intro", 0, 8), ("riff", 8, 16), ("verse 1a", 16, 24), ("verse 1b", 24, 32), ("bridge 1", 32, 48), ("chorus 1", 48, 64), ("interlude", 64, 72),
        ("verse 2", 72, 88), ("bridge 2", 88, 96), ("break", 96, 100), ("build", 100, 104), ("key change", 104, 120), ("outro", 120, 124)]


def plot(x, a, b, path, title):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    s = x[int(a * 48):int(b * 48)]
    win, hop = 2048, 192
    idx = np.arange(win)[None] + hop * np.arange((len(s) - win) // hop)[:, None]
    S = db(np.abs(np.fft.rfft(s[idx] * np.hanning(win), 4096, axis=1)) ** 2 / win ** 2 * 16)
    k = int(4500 / SR * 4096)
    fig = plt.figure(figsize=(16, 6.5))
    plt.imshow(S[:, :k].T, origin="lower", aspect="auto", extent=[a / 1000, b / 1000, 0, 4500], vmin=S.max() - 55, vmax=S.max(), cmap="magma")
    plt.title(title)
    fig.tight_layout()
    fig.savefig(path, dpi=75)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    T.add_args(ap)
    ap.add_argument("--quick", action="store_true", help="no solos")
    ap.add_argument("--plots", metavar="DIR", help="also write spectrograms (needs matplotlib)")
    args = ap.parse_args()
    mix, quick = None, args.quick
    nm = "C C# D D# E F F# G G# A A# B".split()
    note = lambda q: f"{nm[q % 12]}{q // 12 - 1}"
    song = T.from_args(args)
    p, st = B.make(song, None, mix)
    on = (st.gain > 0).astype(int)
    print("generator on/off switches:", int(np.abs(np.diff(on)).sum()))
    e3 = P.check3(st)
    x = P.heard(P.render3(st, interp=False))
    a = np.abs(p.x.zm)
    print(f"check3 {e3 or 'OK'}, {len(P.pack3(st)):,} B, limiter {p.limited * 100:.2f}%, |Z| median {np.median(a[a > 0]):.0f}, 99% {np.percentile(a, 99):.0f}, last sound {np.flatnonzero(st.gain > 1)[-1] / 2000:.2f} s of {len(st) / 2000:.2f}")
    bad, _ = melody(x, song)
    lay = {}
    if not quick:
        jobs = ["lead", "riff", "bass", "chords", "kick", "clap", "hat", "tom", "echo"]
        pitched = {"lead", "riff", "bass", "chords", "echo"}
        J = [({j}, mix, False) for j in jobs] + [({"riff", "bass", "chords"}, mix, False), (pitched, mix, False), (pitched, mix, True)]
        with ProcessPoolExecutor(4) as ex:
            lay = dict(zip(jobs + ["r+b+c", "im0", "im1"], ex.map(solo, J)))
        for tag, k in (("off", "im0"), ("on ", "im1")):
            y = lay.pop(k)
            im = images(y, song)
            for nme, bars in (("intro", range(0, 8)), ("riff", range(8, 16)), ("interlude", range(64, 72)), ("outro", range(120, 124))):
                fv = images_free(y, song, bars)
                v = [q[0] for q in fv]
                w = max(fv)
                print(f"   {nme}: median {np.median(v):.1f}, 90% {np.percentile(v, 90):.1f}, worst {w[0]:.1f} dB ({w[1]:.0f} Hz, bar {w[2]}.{w[3]})", end="")
            print()
            al = np.concatenate([np.array(v) for v in im.values()])
            print(f"images >1.9 kHz re melody, gain interp {tag}: median {np.median(al):.1f}, 90% {np.percentile(al, 90):.1f}, worst {al.max():.1f} dB | per note (90%): " +
                  " ".join(f"{note(q)} {np.percentile(im[q], 90):.0f}" for q in sorted(im)))
        _, lev = melody(lay["lead"], song, log=lambda *_: None)
        L = {q: np.median(v) for q, v in lev.items()}
        ref = np.mean(list(L.values()))
        print("melody loudness per pitch re mean (dB): " + " ".join(f"{note(q)} {L[q] - ref:+.1f}" for q in sorted(L)))
    E = {k: env(v) for k, v in lay.items()}
    tot = env(x)
    print(f"{'as heard, dB':12s} total " + "".join(f"{k:>13s}" for k in E) + " | roughness mean (90%) | spectrum <520 -780 -1150 -1700 -2300 -3500 >3500")
    for name, b0, b1 in SECT:
        t0, t1 = song.ms(b0), song.ms(b1)
        i, j = int(t0 / 5), int(t1 / 5)
        row = f"{name:12s} {db(tot[i:j].mean()):5.1f} "
        lead = db(E["lead"][i:j][E["lead"][i:j] > 1e-7].mean()) if E and (E["lead"][i:j] > 1e-7).any() else None
        for k in E:                                              # level while sounding, relative to the melody (or to the total)
            v = E[k][i:j]
            on = v > max(v.max() * 0.01, 1e-7)
            if on.sum() < 5:
                row += f"{'.':>13s}"
                continue
            l = db(v[on].mean())
            row += f"{l - (lead if lead is not None and k != 'lead' else 0 if k == 'lead' else db(tot[i:j].mean())):+8.1f} {100 * on.mean():3.0f}%"
        r = roughness(x, t0, t1)
        print(row + f" | {r.mean():.3f} ({np.percentile(r, 90):.3f}) | " + " ".join(f"{v:5.1f}" for v in spectrum(x, t0, t1)))
    grid = np.array([song.ms(b, s) for b in range(126) for s in sorted({v / 2 for v in range(32)} | {v * 4 / 3 for v in range(12)})])
    ev = np.array([t for l, t in p.log if l != "echo"])
    d = np.array([np.abs(grid - t).min() for t in ev])
    print(f"timing: {len(ev)} events, {100 * np.mean(d <= 1):.1f}% within 1 ms of the grid")
    if args.plots:
        out = args.plots
        os.makedirs(out, exist_ok=True)
        for name, b0, b1 in (("p_intro", 0, 2), ("p_verse", 16, 18), ("p_bridge", 32, 34), ("p_chorus", 56, 58), ("p_build", 102, 105), ("p_final", 112, 114)):
            plot(x, song.ms(b0), song.ms(b1), os.path.join(out, name + ".png"), name)
    return 1 if e3 or bad else 0


if __name__ == "__main__":
    sys.exit(main())
