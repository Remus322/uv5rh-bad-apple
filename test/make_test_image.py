#!/usr/bin/env python3
"""Synthetic Bad Apple player test image (docs/SPEC.md "NOR image layout") + a 2 MB NOR image for the CYBER emulator.

    python make_test_image.py --out test.img [--nor-out nor.bin] [--codec bav1|raw] [--seconds 8] [--fps 30]

Video: a white disc (r=18) moving on a black 160x120 field (one revolution of a Lissajous path), plus a frame
counter bar along the bottom row (frame k: the leftmost k % 161 pixels of row 119 are white) so screenshots show
which frame is on the panel. --codec bav1 encodes with tools/vcodec.py (the real decoder, fw/src/vdec.c);
--codec raw writes uncompressed frames for the placeholder decoder (fw/src/vdec_stub.c, build.ps1 -Stub).
Audio (BATS3 stream, one 2 kHz word + gain track), ends 600 ms after the video: play_tone() has passages where both
values, only the gain or only the word change in every tick, one-tick blips, holds, silence, and an odd tick count.
stress_tone() changes both values in every tick for a whole song. play_leds() is a matching LED track.
"""
import argparse
import math
import os
import struct
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(os.path.dirname(HERE), 'tools')

MAGIC = 0x4C504142
NOR_BASE = 0x010000
NOR_SIZE = 0x200000


def make_frames(w, h, n):
    import numpy as np
    yy, xx = np.mgrid[0:h, 0:w]
    frames = []
    for k in range(n):
        a = 2 * math.pi * k / n
        cx = w / 2 + (w / 2 - 22) * math.sin(a)
        cy = h / 2 + (h / 2 - 22) * math.sin(2 * a)
        f = (((xx - cx) ** 2 + (yy - cy) ** 2) <= 18 * 18).astype(np.uint8)
        f[h - 1, :] = 0
        f[h - 1, :min(w, k % (w + 1))] = 1
        frames.append(f)
    return frames


def pack_raw(frames):
    import numpy as np
    return b''.join(np.packbits(f, axis=1).tobytes() for f in frames)


# ---- BATS3 reference (SPEC: 20 bits per tick, word >> 3 in bits 0..12, gain in bits 13..19, two ticks in 5 bytes)
class Tone:
    """word: tone words for REG_71 (multiples of 8), gain: 1..127; one entry per 0.5 ms; a rest is IDLE at gain 1 (the
    generator never stops: that clicks). interp: header flag bit 0, the radio moves the gain in two steps per tick."""
    IDLE = 312

    def __init__(self, word, gain, interp=False):
        import numpy as np
        self.interp = bool(interp)
        self.gain = np.asarray(gain, int)
        self.word = np.asarray(word, int)
        assert not (self.word & 7).any() and (self.word > 0).all() and (self.gain > 0).all() and (self.gain < 128).all()

    def __len__(self):
        return len(self.word)


def pack3(t):
    out = bytearray()
    v = [int(w) >> 3 | int(g) << 13 for w, g in zip(t.word, t.gain)]
    for i in range(0, len(v), 2):
        out += (v[i] | (v[i + 1] if i + 1 < len(v) else 0) << 20).to_bytes(5, 'little')
    return struct.pack('<IHHII', 0x33544142, 2000, int(t.interp), len(v), len(out)) + bytes(out)


def unpack3(blob):
    magic, hz, flags, n, ln = struct.unpack_from('<IHHII', blob)
    assert (magic, hz, flags & ~1, ln) == (0x33544142, 2000, 0, (n + 1) // 2 * 5), 'not a BATS3 stream'
    v = []
    for i in range(16, 16 + ln, 5):
        q = int.from_bytes(blob[i:i + 5], 'little')
        v += [q & 0xFFFFF, q >> 20]
    return Tone([(x & 0x1FFF) << 3 for x in v[:n]], [x >> 13 for x in v[:n]], flags & 1)


def _random_steps(rng, lo, hi, n):
    """Random values that differ from their predecessor in every tick."""
    import numpy as np
    return lo + np.cumsum(rng.integers(1, hi - lo, n)) % (hi - lo)


def play_tone(video_ms, interp=False):
    import numpy as np
    rng = np.random.default_rng(7)
    n = (video_ms + 600) * 2 - 1
    w, g = np.full(n, Tone.IDLE), np.ones(n, int)
    w[:2000], g[:2000] = _random_steps(rng, 80, 8192, 2000) * 8, _random_steps(rng, 1, 128, 2000)     # both, every tick
    w[2000:2600], g[2000:2600] = 9000, 80                                       # held: no writes
    w[2600:3200], g[2600:3200] = 9000, _random_steps(rng, 1, 128, 600)          # only the gain
    w[3200:3800], g[3200:3800] = _random_steps(rng, 80, 8192, 600) * 8, 90      # only the word
    w[3800:4000:2], g[3800:4000:2] = 12000, 127                                 # note and rest in every other tick
    k, stop = 4400, n - 40                                                      # 200 ms silence, then sparse changes
    while k < stop:
        d = int(rng.integers(1, 40))
        w[k:min(k + d, stop)], g[k:min(k + d, stop)] = int(rng.integers(80, 8192)) * 8, int(rng.integers(1, 128))
        k += d
    return Tone(w, g, interp)


def stress_tone(n_ms, seed=11, interp=False):
    """Worst case: word and gain change in every tick (4000 register writes/s, 6000 with interp)."""
    import numpy as np
    rng = np.random.default_rng(seed)
    n = n_ms * 2
    return Tone(_random_steps(rng, 80, 8192, n) * 8, _random_steps(rng, 1, 128, n), interp)


def play_leds(end_ms):
    """[(ms, red, green)]: at frame 0, single changes, a burst of 20 events 1 ms apart (more than the radio buffers),
    then one change every 90 ms; both LEDs stay on at the end."""
    ev = [(0, 1, 0), (250, 0, 1), (500, 1, 1), (501, 0, 0)]
    ev += [(1200 + i, i & 1, i >> 1 & 1) for i in range(20)]
    ev += [(t, i & 1, (i // 2) & 1) for i, t in enumerate(range(1300, end_ms, 90))]
    return ev + [(end_ms, 1, 1)]


def pack_leds(ev):
    return b''.join(struct.pack('<I', t | r << 24 | g << 25) for t, r, g in ev)


def build_image(codec, seconds, fps, w=160, h=120, pad=0, bad_pcrc=False, tone=None, leds=b'', version=3, audio=None):
    """tone: Tone (default: play_tone), audio: blob to use instead of the packed tone. Returns (image, Tone, frame count)."""
    n = int(seconds * fps)
    frames = make_frames(w, h, n)
    if codec == 'raw':
        video = pack_raw(frames)
    else:
        sys.path.insert(0, TOOLS)
        import vcodec
        video, _ = vcodec.encode_frames(frames)
    tone = play_tone(int(seconds * 1000)) if tone is None else tone
    if audio is None:
        audio = pack3(tone)
    return assemble_image(w, h, fps, 1, n, video, audio, pad, bad_pcrc, version, leds), tone, n


def assemble_image(w, h, fps_num, fps_den, n, video, audio, pad=0, bad_pcrc=False, version=3, leds=b''):
    """SPEC image: header + video + audio + LED events + optional filler."""
    video_off = 64
    audio_off = video_off + len(video)
    led_off = audio_off + len(audio)
    total = led_off + len(leds) + pad          # pad: filler after the audio (upload tests)
    body = bytearray(total - 64)
    body[video_off - 64:video_off - 64 + len(video)] = video
    body[audio_off - 64:audio_off - 64 + len(audio)] = audio
    body[led_off - 64:led_off - 64 + len(leds)] = leds
    body[led_off - 64 + len(leds):] = bytes((i * 7 + 3) & 0xFF for i in range(pad))
    pcrc = zlib.crc32(bytes(body)) & 0xFFFFFFFF
    if bad_pcrc:
        pcrc ^= 1
    hdr = struct.pack('<IHHHHHHIIIIIIIII', MAGIC, version, 64, w, h, fps_num, fps_den, n, video_off, len(video),
                      audio_off, len(audio), total, pcrc, led_off if leds else 0, len(leds))
    hdr += b'\x00' * (60 - len(hdr))
    hdr += struct.pack('<I', zlib.crc32(hdr) & 0xFFFFFFFF)
    assert len(hdr) == 64
    return hdr + bytes(body)


def make_nor(img=None):
    sys.path.insert(0, HERE)
    import emu_harness  # noqa: F401  (puts the CYBER-5RH emulator on the path)
    from devices import synthetic_factory_cal
    nor = bytearray(b'\xff' * NOR_SIZE)
    synthetic_factory_cal(nor)          # the emulator's default factory calibration at 0xF000
    if img is not None:
        nor[NOR_BASE:NOR_BASE + len(img)] = img
    return nor


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('--nor-out')
    ap.add_argument('--codec', choices=('bav1', 'raw'), default='bav1')
    ap.add_argument('--seconds', type=float, default=8)
    ap.add_argument('--fps', type=int, default=30)
    ap.add_argument('--pad', type=int, default=0, help='filler bytes after the audio (bigger upload tests)')
    ap.add_argument('--bad-pcrc', action='store_true', help='wrong payload CRC (upload rejection test)')
    a = ap.parse_args()
    img, tr, n = build_image(a.codec, a.seconds, a.fps, pad=a.pad, bad_pcrc=a.bad_pcrc,
                             leds=pack_leds(play_leds(int(a.seconds * 1000))))
    with open(a.out, 'wb') as f:
        f.write(img)
    if a.nor_out:
        with open(a.nor_out, 'wb') as f:
            f.write(make_nor(img))
    print('%s: %d bytes, %d frames, %d audio ticks (%s)' % (a.out, len(img), n, len(tr), a.codec))


if __name__ == '__main__':
    main()
