"""Run fw/src/vdec.c (ARM build out/vdec_arm.elf, CYBER compiler flags) on Unicorn over an image and count the
executed Thumb instructions per vdec_next() call. Cycle estimate = instructions x CPI (SPEC: ~1.5 from flash).
usage: python arm_cycles.py <image.img> [--frames a:b] [--top 10]"""
import argparse, struct, sys, os
import numpy as np
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UC_HOOK_BLOCK
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3
from elftools.elf.elffile import ELFFile
import capstone

HERE = os.path.dirname(os.path.abspath(__file__))
IMG_BASE = 0x60000000
RET = 0x0800F000          # return trap address (inside flash, never code)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("img")
    ap.add_argument("--elf", default=os.path.join(HERE, "out", "vdec_arm.elf"))
    ap.add_argument("--frames")
    ap.add_argument("--top", type=int, default=8)
    ap.add_argument("--csv")
    ap.add_argument("--verify", action="store_true", help="compare every ARM frame + row_changed with tools/vcodec.py")
    a = ap.parse_args()
    img = open(a.img, "rb").read()
    w, h = struct.unpack_from("<HH", img, 8)
    nfr, voff, vlen = struct.unpack_from("<III", img, 16)
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    uc.mem_map(0x08000000, 0x10000)
    uc.mem_map(0x20000000, 0x4000)
    uc.mem_map(IMG_BASE, (len(img) + 0xFFFF) & ~0xFFFF)
    uc.mem_write(IMG_BASE, img)
    syms = {}
    with open(a.elf, "rb") as f:
        elf = ELFFile(f)
        for seg in elf.iter_segments():
            if seg["p_type"] == "PT_LOAD" and seg["p_filesz"]:
                uc.mem_write(seg["p_paddr"], seg.data())
        for s in elf.get_section_by_name(".symtab").iter_symbols():
            syms[s.name] = s["st_value"]
    md = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB | capstone.CS_MODE_MCLASS)
    cache, cnt = {}, [0]

    def blk(uc_, addr, size, _):
        k = (addr, size)
        n = cache.get(k)
        if n is None:
            n = cache[k] = sum(1 for _ in md.disasm_lite(bytes(uc_.mem_read(addr, size)), addr))
        cnt[0] += n
    uc.hook_add(UC_HOOK_BLOCK, blk)

    def call(fn, *args):
        for r, v in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), args):
            uc.reg_write(r, v)
        uc.reg_write(UC_ARM_REG_SP, 0x20004000)
        uc.reg_write(UC_ARM_REG_LR, RET | 1)
        cnt[0] = 0
        uc.emu_start(syms[fn] | 1, RET)
        return uc.reg_read(UC_ARM_REG_R0), cnt[0]

    ref = None
    if a.verify:
        sys.path.insert(0, os.path.join(HERE, "..", "..", "tools"))
        import vcodec
        ref = vcodec.decode(img[voff:voff + vlen], w, h)
    bad = 0
    call("h_init", voff, vlen, w, h)
    f0, f1 = (0, nfr) if not a.frames else map(int, a.frames.split(":"))
    res = []
    for i in range(nfr):
        r, n = call("h_next")
        if not r:
            break
        if ref is not None:
            pf, prc = next(ref)
            fbm = np.frombuffer(bytes(uc.mem_read(syms["fb"], h * (w // 8))), np.uint8).reshape(h, w // 8)
            rcm = np.frombuffer(bytes(uc.mem_read(syms["rc"], h)), np.uint8)
            if not np.array_equal(np.packbits(pf, axis=1), fbm) or not np.array_equal(prc, rcm):
                bad += 1
                if bad < 5:
                    print(f"  MISMATCH frame {i}")
        if f0 <= i < f1:
            res.append((i, n))
    if ref is not None:
        print(f"ARM vs Python reference: {'all frames identical' if not bad else f'{bad} frames differ'}"
              f" ({i if not r else nfr} frames)")
    arr = np.array([n for _, n in res])
    print(f"{a.img}: {w}x{h}, {len(res)} frames measured; instructions/frame avg {arr.mean():.0f}, "
          f"max {arr.max()} (frame {res[int(arr.argmax())][0]})")
    for cpi in (1.0, 1.5, 2.0):
        print(f"  CPI {cpi}: max {arr.max() * cpi / 120e3:.2f} ms, avg {arr.mean() * cpi / 120e3:.3f} ms per frame at 120 MHz")
    for i, n in sorted(res, key=lambda t: -t[1])[:a.top]:
        print(f"  frame {i}: {n} instr")
    if a.csv:
        np.savetxt(a.csv, np.array(res), fmt="%d", delimiter=",", header="frame,instructions")


if __name__ == "__main__":
    main()
