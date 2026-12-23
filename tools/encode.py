"""Bad Apple image encoder: video + BATS3 music + LED track -> badapple.img (docs/SPEC.md "NOR image layout", version 3).

  python tools/encode.py --video VIDEO --bats3 build/music.bats3 --leds build/leds.bin --out badapple.img --preview preview.mp4

Video: ffmpeg decodes the first real video stream (attached cover art is ignored), scales it with area averaging into
--size (aspect kept, letterboxed in black), converts to gray; frames are box-averaged from the source rate to --fps
(60 -> 30: mean of each pair), thresholded with temporal hysteresis and coded with the BAV1 codec (tools/vcodec.py,
docs/CODEC.md). --fps auto (default) uses 30 and falls back to 24/20/15 only if the image would not fit the window.
Audio: a BATS3 stream (one 2 kHz pitch + gain track, written by tools/arrange.py): --bats3 FILE, default
build/music.bats3. LEDs: --leds FILE (raw 4-byte events), default build/leds.bin. Missing music or LEDs is an
error unless asked for with --silent / --no-leds. To change only these of an existing image use tools/replace_audio.py.
"""
import argparse
import json
import os
import struct
import subprocess
import sys
import time
import zlib
from fractions import Fraction

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import vcodec  # noqa: E402

FFMPEG = os.environ.get("FFMPEG", "ffmpeg")
FFPROBE = os.environ.get("FFPROBE", os.path.join(os.path.dirname(FFMPEG), "ffprobe"))
MAGIC = 0x4C504142
HDR = 64
WINDOW = 0x1F0000 - 0x010000          # 1,966,080 B
VERSION = 3                           # BATS3 audio + LED track (1, 2 = the images of firmware v1.x, v2.0)
BATS_MAGIC, BATS_HZ, BATS_HDR = 0x33544142, 2000, 16
SILENT_BATS = struct.pack("<IHHII", BATS_MAGIC, BATS_HZ, 0, 0, 0)
DEFAULT_BATS = os.path.join(os.path.dirname(HERE), "build", "music.bats3")
DEFAULT_LEDS = os.path.join(os.path.dirname(HERE), "build", "leds.bin")


# ------------------------------------------------------------------ audio section
def check_bats3(blob):
    """Number of ticks of a BATS3 blob; ValueError when the radio would refuse it."""
    if len(blob) < BATS_HDR:
        raise ValueError("not a BATS3 stream (too short)")
    magic, hz, flags, n, ln = struct.unpack_from("<IHHII", blob, 0)
    if magic != BATS_MAGIC:
        raise ValueError(f"not a BATS3 stream (magic {magic:08X})")
    if hz != BATS_HZ or flags & ~1:          # bit 0: the radio interpolates the gain at 4 kHz
        raise ValueError(f"unsupported BATS3 stream ({hz} ticks/s, flags {flags})")
    if ln != (n + 1) // 2 * 5 or BATS_HDR + ln > len(blob):
        raise ValueError(f"damaged BATS3 stream ({n} ticks, {ln} bytes, file has {len(blob) - BATS_HDR})")
    return n


def load_bats(path):
    """Reads and checks a BATS3 file; exits with a message when it is not usable."""
    with open(path, "rb") as f:
        blob = f.read()
    try:
        n = check_bats3(blob)
    except ValueError as e:
        sys.exit(f"{path}: {e}")
    print(f"audio: {path}: {len(blob):,} B, {n / BATS_HZ:.1f} s")
    return blob[:BATS_HDR + (n + 1) // 2 * 5]


def load_leds(path):
    """Reads and checks an LED event file: u32 LE each, bits 0..23 ms, 24 red, 25 green, times not descending."""
    with open(path, "rb") as f:
        blob = f.read()
    if len(blob) % 4:
        sys.exit(f"{path}: not an LED event file (length is not a multiple of 4)")
    ev = struct.unpack(f"<{len(blob) // 4}I", blob)
    t = [e & 0xFFFFFF for e in ev]
    if any(e >> 26 for e in ev) or any(b < a for a, b in zip(t, t[1:])):
        sys.exit(f"{path}: not an LED event file (unknown bits or times not in order)")
    print(f"leds: {path}: {len(ev)} events" + (f", last at {t[-1] / 1000:.1f} s" if ev else ""))
    return blob


# ------------------------------------------------------------------ image header
def build_image(w, h, fps_num, fps_den, nframes, video, audio, leds=b""):
    """audio: BATS3 blob, empty = silent. leds: LED events, empty = none."""
    audio = audio or SILENT_BATS
    video_off = HDR
    audio_off = (video_off + len(video) + 3) & ~3
    led_off = (audio_off + len(audio) + 3) & ~3 if leds else 0
    total = led_off + len(leds) if leds else audio_off + len(audio)
    body = bytearray(total - HDR)
    body[0:len(video)] = video
    body[audio_off - HDR:audio_off - HDR + len(audio)] = audio
    if leds:
        body[led_off - HDR:] = leds
    payload_crc = zlib.crc32(body) & 0xFFFFFFFF
    hdr = struct.pack("<IHHHHHHIIIIIIIII8s", MAGIC, VERSION, HDR, w, h, fps_num, fps_den, nframes,
                      video_off, len(video), audio_off, len(audio), total, payload_crc, led_off, len(leds), b"\0" * 8)
    hdr += struct.pack("<I", zlib.crc32(hdr) & 0xFFFFFFFF)
    assert len(hdr) == HDR
    return hdr + bytes(body)


def parse_image(img):
    f = struct.unpack_from("<IHHHHHHIIIIIIIII", img, 0)
    keys = ("magic", "version", "hdr_size", "width", "height", "fps_num", "fps_den", "frame_count", "video_off",
            "video_len", "audio_off", "audio_len", "total_len", "payload_crc", "led_off", "led_len")
    d = dict(zip(keys, f))
    d["header_crc"] = struct.unpack_from("<I", img, 60)[0]
    d["header_crc_ok"] = d["header_crc"] == zlib.crc32(img[:60]) & 0xFFFFFFFF
    d["payload_crc_ok"] = d["payload_crc"] == zlib.crc32(img[HDR:d["total_len"]]) & 0xFFFFFFFF
    d["magic_ok"] = d["magic"] == MAGIC
    return d


# ------------------------------------------------------------------ video input
def probe(path):
    out = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "V:0", "-show_entries",
                          "stream=width,height,r_frame_rate,avg_frame_rate,duration,nb_frames", "-of", "json", path],
                         capture_output=True, text=True, check=True).stdout
    st = json.loads(out)["streams"][0]
    return st["width"], st["height"], Fraction(st["r_frame_rate"])


def gray_frames(path, w, h, start=0.0, duration=None):
    """Yield source-rate gray frames (h x w uint8), aspect-preserving area scale + black letterbox."""
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=decrease:flags=area,"
          f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black,format=gray")
    cmd = [FFMPEG, "-v", "error"]
    if start:
        cmd += ["-ss", str(start)]
    cmd += ["-i", path]
    if duration:
        cmd += ["-t", str(duration)]
    cmd += ["-map", "0:V:0", "-vf", vf, "-f", "rawvideo", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    n = w * h
    while True:
        buf = p.stdout.read(n)
        if len(buf) < n:
            break
        yield np.frombuffer(buf, np.uint8).reshape(h, w)
    p.stdout.close()
    if p.wait() != 0:
        raise RuntimeError("ffmpeg decode failed")


def resample(frames, src_fps, dst_fps):
    """Box-average source frames into output frame intervals: output frame k = mean of the source frames whose
    index lies in [round(k*S/D), round((k+1)*S/D)); exact pairs for 60 -> 30."""
    ratio = Fraction(src_fps) / Fraction(dst_fps)
    k, acc, cnt, i = 0, None, 0, 0
    end = round(ratio)
    for f in frames:
        if i >= end and cnt:
            yield (acc / cnt + 0.5).astype(np.uint8)
            k += 1
            end = round((k + 1) * ratio)
            acc, cnt = None, 0
        if i >= round(k * ratio):
            acc = f.astype(np.float32) if acc is None else acc + f
            cnt += 1
        i += 1
    if cnt:
        yield (acc / cnt + 0.5).astype(np.uint8)


def binarize(frames, threshold=128, hysteresis=16):
    """1 = white. Temporal hysteresis: a pixel whose gray value is within +-hysteresis of the threshold keeps its
    previous value (suppresses edge flicker from compression noise)."""
    prev = None
    for g in frames:
        b = (g >= threshold).astype(np.uint8)
        if hysteresis and prev is not None:
            keep = np.abs(g.astype(np.int16) - threshold) < hysteresis
            b[keep] = prev[keep]
        prev = b
        yield b


# ------------------------------------------------------------------ preview
def write_preview(path, img, video_src=None, start=0.0, scale=4):
    hd = parse_image(img)
    w, h = hd["width"], hd["height"]
    data = img[hd["video_off"]:hd["video_off"] + hd["video_len"]]
    fps = f"{hd['fps_num']}/{hd['fps_den']}"
    pw, ph = 160, 128                       # as on the panel: letterboxed in 160x128
    ox, oy = (pw - w) // 2, (ph - h) // 2
    gif = path.lower().endswith(".gif")
    cmd = [FFMPEG, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{pw}x{ph}", "-r", fps, "-i", "-"]
    if not gif and video_src:
        cmd += ["-ss", str(start), "-i", video_src, "-map", "0:v", "-map", "1:a?", "-shortest", "-c:a", "aac"]
    if gif:
        cmd += ["-vf", f"scale={pw * 2}:{ph * 2}:flags=neighbor", path]
    else:
        cmd += ["-vf", f"scale={pw * scale}:{ph * scale}:flags=neighbor", "-c:v", "libx264", "-crf", "18",
                "-pix_fmt", "yuv420p", path]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    panel = np.zeros((ph, pw), np.uint8)
    n = 0
    for fr, _ in vcodec.decode(data, w, h):
        panel[oy:oy + h, ox:ox + w] = fr * 255
        p.stdin.write(panel.tobytes())
        n += 1
    p.stdin.close()
    if p.wait() != 0:
        raise RuntimeError("ffmpeg preview encode failed")
    return n


# ------------------------------------------------------------------ main
def encode_video(args, fps, w, h):
    src_w, src_h, src_fps = probe(args.video)
    t = time.time()
    enc = vcodec.VideoEncoder(w, h)
    frames = binarize(resample(gray_frames(args.video, w, h, args.start, args.duration), src_fps, fps),
                      args.threshold, args.hysteresis)
    for f in frames:
        enc.add(f)
    data = enc.finish()
    return data, enc.stats, (src_w, src_h, src_fps), time.time() - t


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--video", required=True)
    ap.add_argument("--bats3", help="music: BATS3 stream file (default: build/music.bats3 if it exists)")
    ap.add_argument("--leds", help="LED events file (default: build/leds.bin if it exists)")
    ap.add_argument("--silent", action="store_true", help="build an image without music on purpose")
    ap.add_argument("--no-leds", action="store_true", help="build an image without an LED track on purpose")
    ap.add_argument("--out", default="badapple.img")
    ap.add_argument("--fps", default="auto", help="output frame rate (e.g. 30, 24, 29.97) or auto (30, else 24/20/15)")
    ap.add_argument("--size", default="160x120", help="WxH, W multiple of 8, <= 160x128 (default 160x120)")
    ap.add_argument("--threshold", type=int, default=128, help="gray level 0..255 above which a pixel is white")
    ap.add_argument("--hysteresis", type=int, default=16, help="temporal hysteresis band around the threshold (0=off)")
    ap.add_argument("--start", type=float, default=0.0, help="start offset into the video, s (tests)")
    ap.add_argument("--duration", type=float, help="encode only this many seconds (tests)")
    ap.add_argument("--preview", help="write what the radio will show (decoded with the reference decoder): .mp4/.gif")
    ap.add_argument("--stats", help="write per-frame codec stats as CSV")
    args = ap.parse_args()

    w, h = (int(v) for v in args.size.lower().split("x"))
    if w % 8 or not (8 <= w <= 160) or not (1 <= h <= 128):
        sys.exit("--size: W must be a multiple of 8, W <= 160, H <= 128")

    # ---- audio, independent of the video encoding
    bats = None if args.silent else args.bats3 or (DEFAULT_BATS if os.path.exists(DEFAULT_BATS) else None)
    led_file = None if args.no_leds else args.leds or (DEFAULT_LEDS if os.path.exists(DEFAULT_LEDS) else None)
    if not bats and not args.silent:
        sys.exit(f"no music: give --bats3 FILE (there is no {DEFAULT_BATS}), or --silent for an image without music")
    if not led_file and not args.no_leds:
        sys.exit(f"no LED track: give --leds FILE (there is no {DEFAULT_LEDS}), or --no-leds for an image without one")
    leds = load_leds(led_file) if led_file else b""
    if bats:
        audio = load_bats(bats)
        if args.start or args.duration:
            print("audio: --start/--duration only cut the video; the music still starts at its own beginning")
    else:
        audio = SILENT_BATS
        print("audio: SILENT image (--silent)")

    fps_list = [30, 24, 20, 15] if args.fps == "auto" else [args.fps]
    for fps_s in fps_list:
        fps = Fraction(str(fps_s)).limit_denominator(1001)
        print(f"video: encoding {w}x{h} @ {float(fps):g} fps ...", flush=True)
        data, stats, (sw, sh, sfps), secs = encode_video(args, fps, w, h)
        img = build_image(w, h, fps.numerator, fps.denominator, len(stats), data, audio, leds)
        if len(img) <= WINDOW:
            break
        print(f"  {len(img):,} B > window {WINDOW:,} B" + (", trying a lower fps" if fps_s != fps_list[-1] else ""))
    else:
        sys.exit(f"image does not fit the NOR window ({len(img):,} > {WINDOW:,} B): refusing to write it")

    with open(args.out, "wb") as f:
        f.write(img)
    nfr = len(stats)
    st = np.array([s[1:] for s in stats]) if stats else np.zeros((0, 4))
    per = np.diff([0] + [s[0] for s in stats])
    print(f"source: {sw}x{sh} @ {float(sfps):g} fps -> {w}x{h} @ {float(fps):g} fps, {nfr} frames "
          f"({nfr / float(fps):.2f} s), threshold {args.threshold}, hysteresis {args.hysteresis}")
    print(f"video stream: {len(data):,} B ({len(data) / max(nfr, 1):.1f} B/frame avg, max frame ~{per.max() if nfr else 0} B), "
          f"encoded in {secs:.1f} s")
    print(f"  coded pixels/frame: avg {st[:, 0].mean():.0f}, max {int(st[:, 0].max())} of {w * h}; "
          f"skip frames {int(st[:, 3].sum())}, inverted frames {int(st[:, 2].sum())}")
    print(f"audio stream: {len(audio):,} B, LED track: {len(leds):,} B")
    print(f"image: {len(img):,} B of {WINDOW:,} B window ({100 * len(img) / WINDOW:.1f} %), free {WINDOW - len(img):,} B"
          f" -> {args.out}")
    if args.stats:
        with open(args.stats, "w") as f:
            f.write("frame,bytes_cum,coded_px,changed_tiles,inv,skip\n")
            for i, s in enumerate(stats):
                f.write(f"{i},{','.join(map(str, s))}\n")
    if args.preview:
        t = time.time()
        n = write_preview(args.preview, img, args.video, args.start)
        print(f"preview: {n} frames decoded by the reference decoder -> {args.preview} ({time.time() - t:.0f} s)")


if __name__ == "__main__":
    main()
