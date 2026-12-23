"""BAV1 1-bit video codec: encoder + Python reference decoder (bit-exact with fw/src/vdec.c).

Format: see docs/CODEC.md. Summary:
  stream = b"BV\\x01\\x00" + one LZMA-style binary range-coded bitstream for the whole video.
  Per frame: EOS bit, SKIP bit, INV bit, then per band of 8 rows: one CHANGED flag per 8x8 tile followed by the
  pixels of the changed tiles of that band (raster order), each coded with a 10-bit context from the current frame
  (causal neighbours) and the previous frame (after the optional inversion).
"""
import numpy as np

MAGIC = b"BV\x01\x00"
TW = 8            # tile width in pixels (one byte)
TH = 8            # tile height (rows per band)
PBITS = 16        # probability precision
PSH = 5
NPIX = 1024       # pixel contexts (10 bits)
C_EOS, C_SKIP, C_INV, C_TILE = NPIX, NPIX + 1, NPIX + 2, NPIX + 3
NPROB = C_TILE + 8
TOP = 1 << 24
P_INIT = 1 << (PBITS - 1)

# ctx bit -> (source, dy, dx); N = frame being decoded (causal), O = previous frame (after INV)
TEMPLATE = [("N", 0, -1), ("N", 0, -2),                      # bits 0, 1: current row x-1, x-2
            ("O", 0, 1), ("N", -1, 1), ("O", 0, 0), ("N", -1, 0), ("O", 0, -1), ("N", -1, -1),  # bits 2..7
            ("O", 1, 0), ("O", -1, 0)]                      # bits 8, 9


def _shifted(a, dy, dx):
    """b[..., y, x] = a[..., y+dy, x+dx], zero outside."""
    h, w = a.shape[-2:]
    p = np.zeros(a.shape[:-2] + (h + 4, w + 4), np.uint16)
    p[..., 2:h + 2, 2:w + 2] = a
    return p[..., 2 + dy:2 + dy + h, 2 + dx:2 + dx + w]


def contexts(N, O):
    ctx = np.zeros(N.shape, np.uint16)
    for i, (src, dy, dx) in enumerate(TEMPLATE):
        ctx |= _shifted(N if src == "N" else O, dy, dx) << i
    return ctx


def tile_changed(N, O):
    h, w = N.shape
    d = N != O
    nb = (h + TH - 1) // TH
    if h % TH:
        d = np.concatenate([d, np.zeros((nb * TH - h, w), bool)])
    return d.reshape(nb, TH, w // TW, TW).any(axis=(1, 3))


class RangeEncoder:
    def __init__(self):
        self.low = 0
        self.range = 0xFFFFFFFF
        self.cache = 0
        self.csize = 1
        self.out = bytearray()
        self.p = [P_INIT] * NPROB

    def _shift_low(self):
        low = self.low
        if low < 0xFF000000 or low >= 1 << 32:
            carry = low >> 32
            temp = self.cache
            while True:
                self.out.append((temp + carry) & 0xFF)
                temp = 0xFF
                self.csize -= 1
                if self.csize == 0:
                    break
            self.cache = (low >> 24) & 0xFF
        self.csize += 1
        self.low = (low & 0x00FFFFFF) << 8

    def encode_seq(self, ctxs, bits):
        """Encode a sequence of (context index, bit). Hot loop: locals only."""
        p = self.p
        low, rng = self.low, self.range
        out = self.out
        cache, csize = self.cache, self.csize
        for c, b in zip(ctxs, bits):
            pc = p[c]
            bound = (rng >> 16) * pc
            if b:
                low += bound
                rng -= bound
                p[c] = pc - (pc >> PSH)
            else:
                rng = bound
                p[c] = pc + ((65536 - pc) >> PSH)
            while rng < TOP:
                rng <<= 8
                # shift_low inline
                if low < 0xFF000000 or low >= 0x100000000:
                    carry = low >> 32
                    temp = cache
                    while True:
                        out.append((temp + carry) & 0xFF)
                        temp = 0xFF
                        csize -= 1
                        if csize == 0:
                            break
                    cache = (low >> 24) & 0xFF
                csize += 1
                low = (low & 0x00FFFFFF) << 8
        self.low, self.range, self.cache, self.csize = low, rng, cache, csize

    def finish(self):
        for _ in range(5):
            self._shift_low()
        return bytes(self.out)


class VideoEncoder:
    """Feed 1-bit frames (uint8 0/1 arrays h x w, 1 = white) with add(); get the stream with finish()."""

    def __init__(self, w, h):
        assert w % 8 == 0 and 8 <= w <= 160 and 1 <= h <= 128
        self.w, self.h = w, h
        self.rc = RangeEncoder()
        self.prev = np.zeros((h, w), np.uint8)
        self.tprev = np.zeros(((h + TH - 1) // TH, w // TW), bool)
        self.stats = []      # per frame: (bytes_so_far, coded_pixels, changed_tiles, inv, skip)

    def add(self, N):
        N = np.asarray(N, np.uint8)
        O = self.prev
        h, w = self.h, self.w
        cs, bs = [C_EOS], [0]
        if np.array_equal(N, O):
            cs.append(C_SKIP)
            bs.append(1)
            self.rc.encode_seq(cs, bs)
            self.tprev[:] = False
            self.stats.append((len(self.rc.out), 0, 0, 0, 1))
            return
        cs.append(C_SKIP)
        bs.append(0)
        t0 = tile_changed(N, O)
        t1 = tile_changed(N, O ^ 1)
        inv = int(t1.sum() < 0.7 * t0.sum())
        cs.append(C_INV)
        bs.append(inv)
        if inv:
            O = O ^ 1
            t0 = t1
        ctx = contexts(N, O)
        nb, nt = t0.shape
        ccat, bcat = [np.array(cs, np.int64)], [np.array(bs, np.int64)]
        above = np.zeros(nt, np.int64)
        coded = 0
        for ty in range(nb):
            f = t0[ty].astype(np.int64)
            left = np.concatenate([[0], f[:-1]])
            fctx = C_TILE + left + 2 * above + 4 * self.tprev[ty].astype(np.int64)
            ccat.append(fctx)
            bcat.append(f)
            above = f
            if f.any():
                y0, y1 = ty * TH, min(h, ty * TH + TH)
                m = np.broadcast_to(np.repeat(t0[ty], TW)[None, :], (y1 - y0, w))
                ccat.append(ctx[y0:y1][m].astype(np.int64))
                bcat.append(N[y0:y1][m].astype(np.int64))
                coded += int(m.sum())
        self.tprev = t0.copy()
        self.rc.encode_seq(np.concatenate(ccat).tolist(), np.concatenate(bcat).tolist())
        self.prev = N.copy()
        self.stats.append((len(self.rc.out), coded, int(t0.sum()), inv, 0))

    def finish(self):
        self.rc.encode_seq([C_EOS], [1])
        return MAGIC + self.rc.finish()


def encode_frames(frames):
    frames = list(frames)
    h, w = frames[0].shape
    e = VideoEncoder(w, h)
    for f in frames:
        e.add(f)
    return e.finish(), e.stats


# ------------------------------------------------------------------ reference decoder
def decode(data, w, h):
    """Generator of (frame uint8[h][w] 0/1, row_changed uint8[h]). Mirrors vdec.c exactly."""
    if data[:4] != MAGIC:
        raise ValueError("bad video stream magic")
    pos = 4
    n = len(data)

    def rd():
        nonlocal pos
        if pos < n:
            v = data[pos]
            pos += 1
            return v
        raise ValueError("stream overrun")

    code = 0
    for _ in range(5):
        code = (code << 8) | rd()
    rng = 0xFFFFFFFF
    p = [P_INIT] * NPROB
    fb = np.zeros((h, w), np.uint8)
    nb, nt = (h + TH - 1) // TH, w // TW
    tprev = [[0] * nt for _ in range(nb)]
    zero_row = np.zeros(w, np.uint8)

    def bit(c):
        nonlocal rng, code
        while rng < TOP:
            rng = (rng << 8) & 0xFFFFFFFF
            code = ((code << 8) | rd()) & 0xFFFFFFFF
        pc = p[c]
        bound = (rng >> 16) * pc
        if code < bound:
            rng = bound
            p[c] = pc + ((65536 - pc) >> PSH)
            return 0
        rng -= bound
        code -= bound
        p[c] = pc - (pc >> PSH)
        return 1

    while True:
        if bit(C_EOS):
            return
        rc = np.zeros(h, np.uint8)
        if bit(C_SKIP):
            tprev = [[0] * nt for _ in range(nb)]
            yield fb.copy(), rc
            continue
        inv = bit(C_INV)
        if inv:
            fb ^= 1
            rc[:] = 1
        old = fb.copy()
        above = [0] * nt
        for ty in range(nb):
            flags = []
            left = 0
            for tx in range(nt):
                f = bit(C_TILE + left + 2 * above[tx] + 4 * tprev[ty][tx])
                flags.append(f)
                left = f
            tprev[ty] = flags
            above = flags
            if not any(flags):
                continue
            xs = [x for x in range(w) if flags[x // TW]]
            for y in range(ty * TH, min(h, ty * TH + TH)):
                n1 = fb[y - 1] if y >= 1 else zero_row
                om = old[y - 1] if y >= 1 else zero_row
                op = old[y + 1] if y + 1 < h else zero_row
                oc = old[y]
                # static part of the context (everything except the two current-row bits)
                pad = lambda r: np.concatenate([[0, 0], r, [0, 0]]).astype(np.int64)
                n1p, ocp = pad(n1), pad(oc)
                st = ((ocp[3:w + 3] << 2) | (n1p[3:w + 3] << 3) | (ocp[2:w + 2] << 4) |
                      (n1p[2:w + 2] << 5) | (ocp[1:w + 1] << 6) | (n1p[1:w + 1] << 7) |
                      (op.astype(np.int64) << 8) | (om.astype(np.int64) << 9)).tolist()
                row = fb[y].tolist()
                for x in xs:
                    c = st[x]
                    if x >= 1:
                        c |= row[x - 1]
                    if x >= 2:
                        c |= row[x - 2] << 1
                    row[x] = bit(c)
                fb[y] = row
                if not inv and not np.array_equal(fb[y], oc):
                    rc[y] = 1
        yield fb.copy(), rc


def stream_frames(data, w, h):
    """Decode all frames (list of uint8 arrays)."""
    return [f for f, _ in decode(data, w, h)]
