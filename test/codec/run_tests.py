"""Codec verification: the C decoder (fw/src/vdec.c, built for the host with zig cc) must reproduce, for every frame,
exactly the frames and row_changed flags of the Python reference decoder (tools/vcodec.py), and both must equal the
frames given to the encoder. Spans from vdec_row_span() are checked against the real changes.

usage: python gen_synth.py, then python run_tests.py [VIDEO]     (VIDEO: also your copy of the real video, 60 fps, a few minutes)
Needs: ffmpeg, and the C compiler of the Python package ziglang.
"""
import os, subprocess, sys, time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
OUT = os.path.join(HERE, "out")
sys.path.insert(0, os.path.join(ROOT, "tools"))
import vcodec, encode  # noqa: E402

EXE = os.path.join(OUT, "host_dec.exe")


def build():
    cmd = [sys.executable, "-m", "ziglang", "cc", "-O2", "-Wall", "-Wextra", "-Werror", "-I", HERE, "-o", EXE,
           os.path.join(HERE, "host_dec.c"), os.path.join(ROOT, "fw", "src", "vdec.c")]
    subprocess.run(cmd, check=True)


def c_decode(img_path, w, h):
    res = os.path.join(OUT, "c_out.bin")
    r = subprocess.run([EXE, img_path, res], capture_output=True, text=True)
    wb = w // 8
    rec = h * wb + h + 2 * h
    raw = np.fromfile(res, np.uint8)
    n = len(raw) // rec
    raw = raw[:n * rec].reshape(n, rec)
    fb = raw[:, :h * wb].reshape(n, h, wb)
    rc = raw[:, h * wb:h * wb + h]
    sp = raw[:, h * wb + h:].reshape(n, h, 2)
    return r.returncode, r.stdout.strip(), fb, rc, sp


def check(name, frames, w, h, img=None):
    t = time.time()
    if img is None:
        data, stats = vcodec.encode_frames(frames)
        img = encode.build_image(w, h, 30, 1, len(stats), data, b"")
    hd = encode.parse_image(img)
    assert hd["header_crc_ok"] and hd["payload_crc_ok"] and hd["magic_ok"], "header/CRC"
    path = os.path.join(OUT, f"t_{name}.img")
    with open(path, "wb") as f:
        f.write(img)
    data = img[hd["video_off"]:hd["video_off"] + hd["video_len"]]
    py = list(vcodec.decode(data, w, h))
    rc_code, msg, cfb, crc, csp = c_decode(path, w, h)
    errs = []
    if rc_code != 0:
        errs.append(f"host_dec exit {rc_code}: {msg}")
    if len(py) != hd["frame_count"] or len(cfb) != len(py):
        errs.append(f"frame count py {len(py)} c {len(cfb)} hdr {hd['frame_count']}")
    prev = np.zeros((h, w // 8), np.uint8)
    for i in range(min(len(py), len(cfb))):
        pf, prc = py[i]
        packed = np.packbits(pf, axis=1)
        if frames is not None and not np.array_equal(pf, frames[i]):
            errs.append(f"frame {i}: python decode != encoder input"); break
        if not np.array_equal(packed, cfb[i]):
            errs.append(f"frame {i}: C frame differs from Python"); break
        if not np.array_equal(prc, crc[i]):
            errs.append(f"frame {i}: row_changed differs"); break
        real = (packed != prev)
        for y in range(h):
            if real[y].any() and not crc[i][y]:
                errs.append(f"frame {i} row {y}: changed but row_changed=0"); break
            if crc[i][y] and real[y].any():
                x0, x1 = csp[i][y]
                nz = np.nonzero(real[y])[0]
                if not (x0 <= nz[0] and nz[-1] < x1):
                    errs.append(f"frame {i} row {y}: span {x0},{x1} misses changes {nz[0]}..{nz[-1]}"); break
        prev = packed
        if errs:
            break
    status = "PASS" if not errs else "FAIL"
    print(f"[{status}] {name}: {w}x{h}, {len(py)} frames, video {hd['video_len']:,} B, "
          f"{time.time() - t:.1f} s; C: {msg}")
    for e in errs:
        print("    " + e)
    return not errs


def blobs(w, h, n, seed):
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w]
    out = []
    c = rng.uniform(0, 1, (5, 4))
    for i in range(n):
        f = np.zeros((h, w), np.uint8)
        for k in range(5):
            cx = (c[k, 0] + 0.03 * i * c[k, 2]) % 1 * w
            cy = (c[k, 1] + 0.02 * i * c[k, 3]) % 1 * h
            f ^= (((xx - cx) ** 2 + (yy - cy) ** 2) < (0.05 + 0.1 * c[k, 2]) * w * h).astype(np.uint8)
        if i % 17 == 9:
            f ^= 1
        if i % 23 == 5:
            f = out[-1].copy() if out else f
        out.append(f)
    return out


def robustness():
    """Truncated and garbage streams: the C decoder must stop (vdec_next false) without crashing or hanging."""
    fr = blobs(160, 120, 40, 1)
    data, stats = vcodec.encode_frames(fr)
    rng = np.random.default_rng(9)
    cases = {"truncated": data[:len(data) // 2], "garbage": vcodec.MAGIC + rng.integers(0, 256, 3000, np.uint8).tobytes(),
             "bad_magic": b"XX" + data[2:], "empty": vcodec.MAGIC}
    good = True
    for name, d in cases.items():
        img = encode.build_image(160, 120, 30, 1, len(stats), d, b"")
        path = os.path.join(OUT, f"t_robust_{name}.img")
        open(path, "wb").write(img)
        try:
            r = subprocess.run([EXE, path, os.path.join(OUT, "c_out.bin")], capture_output=True, text=True, timeout=20)
            res = f"exit {r.returncode}: {r.stdout.strip()}"
            fine = r.returncode in (0, 1)
        except subprocess.TimeoutExpired:
            res, fine = "TIMEOUT", False
        good &= fine
        print(f"[{'PASS' if fine else 'FAIL'}] robustness {name}: {res}")
    return good


def main():
    os.makedirs(OUT, exist_ok=True)
    build()
    ok = True
    st = np.load(os.path.join(OUT, "synth_stress.npz"))["frames"]
    ok &= check("stress", list(st), 160, 120)
    for (w, h) in ((8, 1), (24, 17), (160, 128), (72, 45), (160, 120)):
        ok &= check(f"blobs_{w}x{h}", blobs(w, h, 60, w * h), w, h)
    synth = os.path.join(OUT, "synth_main.mp4")
    if os.path.exists(synth):
        fr = list(encode.binarize(encode.resample(encode.gray_frames(synth, 160, 120), 30, 30)))
        ok &= check("synth_main", fr, 160, 120)
    ok &= robustness()
    vids = sys.argv[1:]
    if vids:
        fr = list(encode.binarize(encode.resample(encode.gray_frames(vids[0], 160, 120), 60, 30)))
        ok &= check("real_video", fr, 160, 120)
    print("ALL PASS" if ok else "FAILURES")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
