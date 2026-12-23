"""Synthetic test material for the codec (test/codec/out/):
  synth_main.mp4    512x384 @ 30 fps shadow-art-like clip: dancer silhouettes, rapid full-frame flips, falling
                    apples of many sizes, iris wipes, a cross-fade, a skyline pan with fine windows, a bird swarm,
                    expanding rings; with grain, H.264 (goes through the same ffmpeg path as the real video)
  synth_stress.npz  1-bit 160x120 frames for decoder worst cases (noise, flips, checkerboards)
usage: python gen_synth.py [--seconds 40]
"""
import argparse, math, os, subprocess, sys
import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out")
FFMPEG = os.environ.get("FFMPEG", "ffmpeg")
W, H, SS, FPS = 512, 384, 2, 30


def figure(d, cx, cy, t, s, col, phase=0.0):
    P = lambda x, y: (cx + x * s, cy + y * s)
    a, b = math.sin(t * 5 + phase), math.cos(t * 4.3 + phase)
    d.line([P(-u * 90 - 10, -120 + u * 40 + 14 * math.sin(t * 6 + u * 7)) for u in np.linspace(0, 1, 24)],
           fill=col, width=int(16 * s), joint="curve")
    for k in range(5):
        d.line([P(-u * 110 - 10, -125 + k * 5 + u * 50 + 10 * math.sin(t * 7 + u * 9 + k)) for u in np.linspace(0, 1, 20)],
               fill=col, width=max(2, int(2.5 * s)))
    d.ellipse([P(-22, -150), P(22, -104)], fill=col)
    d.polygon([P(-16, -104), P(16, -104), P(26, -30), P(-26, -30)], fill=col)
    d.polygon([P(-26, -40), P(26, -40), P(70 + 10 * a, 30), P(-70 - 10 * b, 30)], fill=col)
    for side, ph in ((-1, a), (1, b)):
        sx, sy = P(side * 14, -96)
        ex, ey = sx + side * 50 * s * math.cos(ph), sy + 50 * s * math.sin(ph)
        d.line([(sx, sy), (ex, ey), (ex + side * 45 * s * math.cos(ph * 1.7), ey + 45 * s * math.sin(ph * 1.7 - 0.8))],
               fill=col, width=int(9 * s), joint="curve")
    for side, ph in ((-1, b), (1, a)):
        sx, sy = P(side * 18, 25)
        kx, ky = sx + side * 20 * s * math.sin(ph), sy + 55 * s
        d.line([(sx, sy), (kx, ky), (kx + side * 10 * s, ky + 55 * s)], fill=col, width=int(11 * s), joint="curve")


def apple(d, cx, cy, r, ang, col):
    d.ellipse([cx - r, cy - r * 0.9, cx + r, cy + r * 0.95], fill=col)
    sx, sy = cx + math.sin(ang) * r * 0.2, cy - r * 0.85
    d.line([(sx, sy), (sx + math.sin(ang) * r * 0.5, sy - r * 0.5)], fill=col, width=max(2, int(r * 0.12)))
    d.ellipse([sx, sy - r * 0.55, sx + r * 0.55, sy - r * 0.25], fill=col)


def render(fi, rng):
    t = fi / FPS
    scene, st = int((t % 40) // 5), (t % 40) % 5
    WW, HH = W * SS, H * SS
    bg, fg = (0, 255) if scene in (1, 6) else (255, 0)
    if scene == 1 and st > 2.5 and int(st * 2) % 2:
        bg, fg = fg, bg
    img = Image.new("L", (WW, HH), bg)
    d = ImageDraw.Draw(img)
    if scene == 0:
        figure(d, WW * (0.15 + 0.7 * st / 5), HH * 0.55, t, 2.6, fg)
    elif scene == 1:
        figure(d, WW * 0.3, HH * 0.55, t, 2.4, fg)
        figure(d, WW * 0.7, HH * 0.55, t, 2.4, fg, 1.3)
    elif scene == 2:
        r2 = np.random.default_rng(7)
        for k in range(40):
            r, x, v, y0, sp = r2.uniform(5, 70), r2.uniform(0, WW), r2.uniform(150, 500), r2.uniform(0, HH), r2.uniform(-3, 3)
            apple(d, x, (y0 + v * st) % (HH + 2 * r) - r, r, t * sp, fg)
    elif scene == 3:
        R = math.hypot(WW, HH) / 2 * (st / 2.5 if st < 2.5 else (5 - st) / 2.5)
        d.ellipse([WW / 2 - R, HH / 2 - R, WW / 2 + R, HH / 2 + R], fill=fg)
        figure(d, WW * 0.5, HH * 0.55, t, 2.0, bg)
    elif scene == 4:
        a = Image.new("L", (WW, HH), 255)
        figure(ImageDraw.Draw(a), WW * 0.35, HH * 0.6, t, 3.0, 0)
        b = Image.new("L", (WW, HH), 0)
        for k in range(6):
            apple(ImageDraw.Draw(b), WW * (0.15 + 0.14 * k), HH * 0.5 + 60 * math.sin(t * 2 + k), 60 + 10 * k, t, 255)
        img = Image.blend(a, b, min(1.0, max(0.0, (st - 1.5) / 2.0)))
    elif scene == 5:
        off = st * 260
        for k in range(30):
            bx = k * 110 - off % 110 - 110
            hg = 200 + (int(k + off // 110) * 97 % 400)
            d.rectangle([bx, HH - hg, bx + 90, HH], fill=fg)
            for wy in range(HH - hg + 12, HH - 10, 22):
                for wx in range(int(bx) + 10, int(bx) + 80, 18):
                    if (wx * 7 + wy * 13 + int(off // 110) * 3) % 5:
                        d.rectangle([wx, wy, wx + 8, wy + 10], fill=bg)
        figure(d, WW * 0.5, HH * 0.35, t, 1.5, fg)
    elif scene == 6:
        r2 = np.random.default_rng(11)
        for k in range(120):
            x0, v, y, w2 = r2.uniform(0, WW), r2.uniform(80, 300), r2.uniform(0, HH), r2.uniform(6, 22)
            x, y, f = (x0 + st * v) % WW, y + 30 * math.sin(t * 3 + k), math.sin(t * 12 + k) * w2 * 0.5
            d.line([(x - w2, y - f), (x, y), (x + w2, y - f)], fill=fg, width=4)
    else:
        for k in range(12):
            R = (st * 120 + k * 70) % 840
            d.ellipse([WW / 2 - R, HH / 2 - R, WW / 2 + R, HH / 2 + R], outline=fg, width=18)
        for k in range(8):
            an = t * 0.8 + k * math.pi / 4
            d.line([(WW / 2, HH / 2), (WW / 2 + 900 * math.cos(an), HH / 2 + 900 * math.sin(an))], fill=fg, width=10)
    a = np.asarray(img.resize((W, H), Image.BOX), np.float32) + rng.normal(0, 3.0, (H, W))
    return np.clip(a, 0, 255).astype(np.uint8)


def write_mp4(path, seconds):
    n = int(seconds * FPS)
    p = subprocess.Popen([FFMPEG, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{W}x{H}",
                          "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-crf", "20", "-pix_fmt", "yuv420p", path],
                         stdin=subprocess.PIPE)
    rng = np.random.default_rng(1)
    for fi in range(n):
        p.stdin.write(render(fi, rng).tobytes())
    p.stdin.close()
    if p.wait():
        sys.exit("ffmpeg failed")
    print(f"wrote {path}: {n} frames")


def write_stress(path):
    w, h = 160, 120
    rng = np.random.default_rng(5)
    fr = [np.zeros((h, w), np.uint8)]
    fr += [rng.integers(0, 2, (h, w), dtype=np.uint8) for _ in range(6)]   # pure noise: all tiles, max entropy
    for _ in range(6):
        fr.append(1 - fr[-1])                                               # full flips of noise
    yy, xx = np.mgrid[0:h, 0:w]
    for i in range(6):
        fr.append(((xx + yy + i) & 1).astype(np.uint8))                     # checkerboards: every pixel changes
        fr.append(((xx // (i + 1) + yy // (i + 1)) & 1).astype(np.uint8))
    for i in range(6):
        f = fr[-1].copy()
        f[rng.random((h, w)) < (0.5 if i % 2 == 0 else 0.1)] ^= 1
        fr.append(f)
    fr += [np.ones((h, w), np.uint8)] * 2
    np.savez_compressed(path, frames=np.array(fr, np.uint8))
    print(f"wrote {path}: {len(fr)} frames")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=40)
    a = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    write_mp4(os.path.join(OUT, "synth_main.mp4"), a.seconds)
    write_stress(os.path.join(OUT, "synth_stress.npz"))
