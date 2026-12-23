"""Tests for tools/leds.py: event format, timing on the beat grid, blink and flash-rate rules, preview frames.
Run:  python test/music/test_leds.py --video VIDEO --midi MIDI
"""
import argparse
import bisect
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import leds as L  # noqa: E402
import leds_preview as P  # noqa: E402
import song as T  # noqa: E402

ap = argparse.ArgumentParser()
T.add_args(ap)
song = T.from_args(ap.parse_args())
blob = L.build_leds(song)
ev = L.decode(blob)
on = L.onsets(ev)
S = song.ms
bar_at = lambda t: bisect.bisect_right([S(b) - 1 for b in range(126)], t) - 1


def test_format():
    assert len(blob) % 4 == 0 and len(ev) > 500
    assert all(v >> 26 == 0 for v, in struct.iter_unpack("<I", blob))
    assert all(a[0] < b[0] and a[1] != b[1] for a, b in zip(ev, ev[1:])), "not sorted, or an event without a change"
    assert ev[0][1] and ev[0][0] == round(S(0)) and ev[0][0] >= 1366, ev[0]
    assert ev[-1][1] == 0 and ev[-1][0] < song.n_ms


def test_on_the_grid():
    grid = sorted([S(b, s) for b in range(125) for s in range(16)] +
                  [S(b, s) for b, k in L.A.FILLS.items() if k == "trip" for s in L.FILL_SLOTS["trip"]])
    for (t, c) in ev:
        if c:                                                 # onsets and colour changes
            i = bisect.bisect_left(grid, t)
            d = min((t - g for g in grid[max(0, i - 1):i + 1]), key=abs)
            assert -10 <= d <= 0.51, (t, d)


def test_every_beat():
    have = set(on)
    for b in list(range(0, 96)) + list(range(100, 120)):
        for sl in (0, 4, 8, 12):
            if (b, sl) == (103, 12):
                continue                                      # the dark beat before the finale
            assert round(S(b, sl)) in have, f"no flash on bar {b} slot {sl}"


def test_blinks():
    start = None
    last_off = None
    for t, c in ev:
        if c and start is None:
            assert last_off is None or t - last_off >= 50, f"dark gap {t - last_off} ms at {t}"
            start = t
        elif not c:
            slow = 96 <= bar_at(start) < 100 or bar_at(start) >= 124
            assert t - start <= (500 if slow else 250), f"lit for {t - start} ms at {start}"
            assert t - start >= 50
            last_off, start = t, None
    assert start is None


def test_flash_rate():
    """<= 3 per second (light as a whole and each LED), except in bursts shorter than 1 s: fills, the end of the build-up
    and the chorus pickups; those stay <= 8 (fills) and <= 4 (pickups)."""
    fast = [(round(S(b, L.FILL_SLOTS[k][0])), round(S(b + 1)), 8) for b, k in L.A.FILLS.items()]
    fast.append((round(S(103, 4)), round(S(103, 11)), 8))
    fast += [(round(S(b, 12)), round(S(b + 1)), 4) for b in range(48, 120)
             if round(S(b, 14)) in set(on) and b not in L.A.FILLS and b != 103]
    assert all(b - a < 1000 for a, b, _ in fast)
    for mask in (L.ORANGE, L.RED, L.GREEN):
        o = L.onsets(ev, mask)
        for i, t in enumerate(o):
            n = bisect.bisect_left(o, t + 1000) - i
            lim = max([3] + [k for a, b, k in fast if a < t + 1000 and b >= t])
            assert n <= lim, f"{n} flashes in the second from {t} ms (limit {lim})"
    for i, t in enumerate(on):                                # sustained: any 4 bars (7 s)
        n = bisect.bisect_left(on, t + 6955) - i
        assert n / 6.955 <= 3.2, (t, n)


def test_preview_frames():
    col = P.frame_colors(ev, 6700)
    lit = [i for i in range(1, 6700) if col[i] and not col[i - 1]]
    assert len(lit) == len(on), "flashes merge or vanish in the preview"
    for f, t in zip(lit, on):
        assert abs(f * 1000 / 30 - t) <= 17 and col[f + 1], (f, t)


if __name__ == "__main__":
    for name, f in list(globals().items()):
        if name.startswith("test_"):
            f()
            print("ok", name)
