#!/usr/bin/env python3
"""Shows the light show next to the video: the LED as a coloured dot in a black strip above the picture.

    python tools/leds_preview.py preview.mp4 [music.wav] [--leds build/leds.bin] [--out build/leds_preview.mp4]

preview.mp4: from encode.py --preview (640x512, 30 fps). music.wav: from arrange.py --wav (default: the sound of preview.mp4). A video frame (33 ms) shows the light if it is
on for most of that frame; a flash is shown for at least 2 frames, with at least 1 dark frame before the next one.
"""
import argparse
import os
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import leds as L  # noqa: E402

FFMPEG = os.environ.get("FFMPEG", "ffmpeg")
W, H, FPS, STRIP = 640, 512, 30, 80
RGB = {L.OFF: (38, 38, 38), L.RED: (255, 30, 20), L.GREEN: (30, 255, 50), L.ORANGE: (255, 170, 0)}


def frame_colors(events, n):
    """Colour of the LED in each of n frames."""
    fr = lambda t: int(t * FPS / 1000 + 0.5)                   # first frame of which t covers at least the later half
    out = np.zeros(n, np.uint8)
    flashes, cur = [], []
    for t, c in events:
        if c:
            cur.append((t, c))
        elif cur:
            flashes.append((cur, t))
            cur = []
    for i, (st, end) in enumerate(flashes):
        a = fr(st[0][0])
        b = max(fr(end), a + 2)
        if i + 1 < len(flashes):
            b = min(b, fr(flashes[i + 1][0][0][0]) - 1)
        for t, c in st:
            out[max(fr(t), a):b] = c
    return out


def dot_strip(color):
    """STRIP x W x 3 picture: the dot, with a soft glow when lit."""
    y, x = np.mgrid[0:STRIP, 0:W]
    r = np.hypot(x - W / 2 + 0.5, y - STRIP / 2 + 0.5)
    a = np.clip(27 - r, 0, 1)
    if color:
        a = np.maximum(a, 0.45 * np.clip((40 - r) / 14, 0, 1))
    return (a[..., None] * np.array(RGB[color])).astype(np.uint8)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("video")
    ap.add_argument("audio", nargs="?")
    ap.add_argument("--leds", default=os.path.join(ROOT, "build", "leds.bin"))
    ap.add_argument("--out", default=os.path.join(ROOT, "build", "leds_preview.mp4"))
    a = ap.parse_args()
    a.audio = a.audio or a.video
    with open(a.leds, "rb") as fh:
        col = frame_colors(L.decode(fh.read()), 1 << 14)
    strips = {c: dot_strip(c).tobytes() for c in RGB}
    dec = subprocess.Popen([FFMPEG, "-v", "error", "-i", a.video, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                           stdout=subprocess.PIPE)
    enc = subprocess.Popen([FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H + STRIP}",
                            "-r", str(FPS), "-i", "-", "-i", a.audio, "-map", "0:v", "-map", "1:a?", "-c:v", "libx264",
                            "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                            "-movflags", "+faststart", a.out], stdin=subprocess.PIPE)
    n = 0
    while True:
        f = dec.stdout.read(W * H * 3)
        if len(f) < W * H * 3:
            break
        enc.stdin.write(strips[int(col[n])])
        enc.stdin.write(f)
        n += 1
    enc.stdin.close()
    if dec.wait() or enc.wait():
        sys.exit("ffmpeg failed")
    print(f"{n} frames, audio {a.audio} -> {a.out}")


if __name__ == "__main__":
    main()
