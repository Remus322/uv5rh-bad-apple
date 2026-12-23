"""Thin harness around the CYBER-5RH emulator (tests/emu of the CYBER-5RH repository, imported,
never modified). CYBER_DIR = its checkout, default ../CYBER-5RH next to this repository.

Adds, for the Bad Apple tests only:
  * 64 KB block erase (0xD8) in the NOR model: the CYBER model ignores it (CYBER never uses it) and reports a
    violation. Here it is implemented with the same semantics as the model's 4 KB erase (WEL, busy time 150 ms)
    and logged as 'BE <addr>'. Any erase/program outside the video window 0x010000..0x1F0000 is still flagged.
  * function-entry hooks (cycle stamps) and an interactive UART link (for upload.py end to end).
  * Probe: what the tests need to know from inside the player (see the class).
  * a command line around the CYBER scenario runner (run_fw.py):
        python emu_harness.py --probe probe.json [--cpi 1.5] [--stall 4000:4300] <run_fw.py arguments>
    --cpi: cycles per instruction (the CYBER model charges 1; the radio runs from flash with wait states, assume
    1.5). --stall A:B: audio_service() returns at once between A and B ms (repeatable), so the music buffer runs dry.
"""
import argparse
import json
import os
import struct
import sys

CYBER_DIR = os.environ.get('CYBER_DIR') or os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), 'CYBER-5RH')
EMU = os.path.join(CYBER_DIR, 'tests', 'emu')
if not os.path.isfile(os.path.join(EMU, 'machine.py')):
    sys.exit('CYBER-5RH emulator not found in %s: clone https://github.com/Remus322/CYBER-5RH next to this repository or set '
             'CYBER_DIR' % EMU)
sys.dont_write_bytecode = True     # never write __pycache__ into the CYBER tree
sys.path.insert(0, EMU)

import devices                              # noqa: E402
from machine import Machine, CYC_PER_MS     # noqa: E402
from unicorn import UC_HOOK_CODE            # noqa: E402
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0  # noqa: E402

VID_LO, VID_HI = 0x010000, 0x1F0000

_orig_finish = devices.NorFlash._finish


def _finish(self):
    c = self.cmd
    if c == 0xD8 and self.n >= 4 and self.wel:
        t = devices._cyc_ms(self.m)
        a = self.addr & ~0xFFFF
        if a < VID_LO or a + 0x10000 > VID_HI:
            self.violations.append('%.3f BE outside the video window at 0x%06X' % (t, a))
        self.mem[a:a + 0x10000] = b'\xff' * 0x10000
        self.ops.append((t, 'BE %06X' % a))
        self.stats['se'] += 16
        self.busy_until = self.m.cyc + int(150 * devices.CPU_HZ / 1000)
        self.wel = False
        return
    _orig_finish(self)


devices.NorFlash._finish = _finish


def nor_window_problems(nor):
    """Violations other than the expected 'outside safe window' notes for writes inside the video window
    (the CYBER model's safe window is CYBER's 0x1F0000..; this firmware's is 0x010000..0x1F0000)."""
    bad = []
    for v in nor.violations:
        if 'outside safe window' in v:
            a = int(v.split(' at 0x')[1].split()[0], 16)
            ln = int(v.split(' len ')[1])
            if VID_LO <= a and a + ln <= VID_HI:
                continue
        bad.append(v)
    for t, op in nor.ops:
        parts = op.split()
        if parts[0] in ('PP', 'SE', 'BE'):
            a = int(parts[1], 16)
            if not (VID_LO <= a < VID_HI):
                bad.append('%.3f %s outside the video window' % (t, op[:40]))
    return bad


def slow_cpu(cpi):
    """Every instruction costs `cpi` cycles from now on (all machines of this process)."""
    orig = Machine.step_chunk

    def step_chunk(self):
        i0 = self.instr
        orig(self)
        self.cyc += int((self.instr - i0) * (cpi - 1.0))
    Machine.step_chunk = step_chunk


class Probe:
    """Watches a running player ELF through its symbols, without changing its behaviour (except --stall).

    starts      [cycle, t0_ms] of every audio_start(); tick k is due at tick_cyc(t0_ms + k / 2)
    stops       cycle of every audio_stop() entered with the engine running
    decoded     cycle at which each frame was decoded and ready to be drawn
    min_fill    fewest bytes in the music buffer at any interrupt while the stream was not completely loaded
    main_bus    BK4819 bus transactions made outside the interrupt while the engine was running (must stay 0)
    frames      per video frame, looked at when the next one starts to decode: bytes (8 pixels) still different between
                the frame and the panel (0 = completely shown in time) and whether anything was drawn
    """
    FB_MAX = 160 // 8 * 128

    def __init__(self, m, stalls=()):
        self.m = m
        self.starts, self.stops, self.frames = [], [], []
        self.main_bus = 0
        self.min_fill = None
        self.decoded, self.ret_hook = [], False
        self.stalls = [(int(a * CYC_PER_MS), int(b * CYC_PER_MS)) for a, b in stalls]
        self.skipped = 0
        self.last_ramwr = 0
        self.stops_seen = -1
        self.buf = self.addr('s_buf')
        self.au = self.addr('s_au')
        self.dbg = self.addr('g_au_dbg')
        if self.addr('vdec_next') is not None:      # inlined in the stub decoder build: no frame statistics
            self.hook('vdec_next', self.on_vdec_next)
        if self.dbg is not None:            # music played by the interrupt
            self.hook('audio_start', self.on_start)
            self.hook('audio_stop', self.on_stop)
            self.hook('bk_xfer', self.on_xfer)
            self.hook('bk_frame', self.on_xfer)
            self.hook('hal_tick_hook', self.on_tick)
            if self.stalls:
                self.hook('audio_service', self.on_service)

    def addr(self, name):
        for k, (a, _sz) in self.m.syms.items():
            if k == name or k.startswith(name + '.'):
                return a
        return None

    def hook(self, name, fn):
        a = self.addr(name)
        if a is None:
            raise RuntimeError('symbol %s not in the ELF' % name)
        a &= ~1
        self.m.uc.hook_add(UC_HOOK_CODE, lambda uc, address, size, ud: fn(uc), None, a, a + 1)

    def tick_cyc(self, ms):
        """Cycle at which hal_millis() becomes ms (TMR6 overflow number ms)."""
        return self.m.tmr6.t0 + ms * CYC_PER_MS

    def engine_mode(self):                  # s_au.mode (0 off, 1 run, 2 stop): after head, pos
        return self.m.uc.mem_read(self.au + 8, 1)[0]

    def on_start(self, uc):
        self.starts.append([self.m.cyc, uc.reg_read(UC_ARM_REG_R0)])

    def on_stop(self, uc):
        if self.engine_mode() == 1:
            self.stops.append(self.m.cyc)

    def on_xfer(self, uc):
        if not self.m.in_isr and self.engine_mode() != 0:
            self.main_bus += 1

    def on_tick(self, uc):
        head, pos, mode, _, _, _, ln = struct.unpack('<IIBBBBI', bytes(uc.mem_read(self.au, 16)))
        if mode == 1 and head < ln and (self.min_fill is None or head - pos < self.min_fill):
            self.min_fill = head - pos

    def on_service(self, uc):
        if any(a <= self.m.cyc < b for a, b in self.stalls):
            self.skipped += 1
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR) | 1)

    def on_vdec_ret(self, uc):
        self.decoded[-1].append(self.m.cyc)

    def on_vdec_next(self, uc):
        if not self.ret_hook:                       # its only call site: hook the return address
            self.ret_hook = True
            a = uc.reg_read(UC_ARM_REG_LR) & ~1
            uc.hook_add(UC_HOOK_CODE, lambda uc, address, size, ud: self.on_vdec_ret(uc), None, a, a + 1)
        rw = self.m.lcd.stats['ramwr']
        if len(self.stops) != self.stops_seen:      # first frame, or first one after a stop: a new pass
            self.stops_seen = len(self.stops)
            self.frames.append([])
            self.decoded.append([])
        else:
            fb = uc.mem_read(self.buf, self.FB_MAX)
            shown = uc.mem_read(self.buf + self.FB_MAX, self.FB_MAX)
            left = 0 if fb == shown else sum(x != y for x, y in zip(fb, shown))
            self.frames[-1].append((left, rw - self.last_ramwr))
        self.last_ramwr = rw

    def result(self):
        m = self.m
        r = {'tmr_t0_cyc': m.tmr6.t0, 'cyc_per_ms': CYC_PER_MS, 'starts': self.starts, 'stops': self.stops,
             'main_bus': self.main_bus, 'min_fill': self.min_fill, 'stalled_calls': self.skipped, 'passes': []}
        for fr, dec in zip(self.frames, self.decoded):
            r['passes'].append({'frames': len(fr), 'decoded_cyc': dec,
                                'dropped': sum(1 for left, n in fr if left and not n),
                                'incomplete': sum(1 for left, n in fr if left and n),
                                'late_frames': [[i, left] for i, (left, n) in enumerate(fr) if left][:200]})
        if self.dbg is not None:
            r['underruns'], r['lost_ticks'] = struct.unpack('<II', bytes(m.uc.mem_read(self.dbg, 8)))
        return r


def measure_isr(m, ms, chunk=16):
    """Runs m for `ms` more milliseconds with a tiny emulation chunk and returns the TMR6 interrupt lengths:
    [(cycles from exception entry to return, BK4819 writes)], 1 cycle per instruction."""
    from machine import TRAMP
    h = struct.unpack('<I', bytes(m.uc.mem_read(0x08001000 + 33 * 4, 4)))[0] & ~1
    out, st = [], {}

    def enter(uc, address, size, ud):
        st['c'], st['w'] = m.cyc, m.bk.stats['writes']

    def leave(uc, address, size, ud):
        if 'c' in st:
            out.append((m.cyc - st.pop('c'), m.bk.stats['writes'] - st['w']))
    hooks = [m.uc.hook_add(UC_HOOK_CODE, enter, None, h, h + 1),
             m.uc.hook_add(UC_HOOK_CODE, leave, None, TRAMP, TRAMP + 1)]
    old, m.chunk = m.chunk, chunk
    end = m.cyc + int(ms * CYC_PER_MS)
    while not m.stopped and m.cyc < end:
        m.next_event_cyc = end
        m.step_chunk()
    m.chunk = old
    for k in hooks:
        m.uc.hook_del(k)
    return out


class Emu:
    def __init__(self, elf, nor_image=None, warp_reads=6):
        opts = {'chunk': 4000, 'warp_reads': warp_reads, 'trace_reads': True, 'batt_mv': 7650}
        if nor_image is not None:
            opts['nor_image'] = bytes(nor_image)
        self.m = Machine(elf, opts)
        self.hits = {}

    def ms(self):
        return self.m.cyc / CYC_PER_MS

    def hook_func(self, name):
        addr = self.m.syms[name][0] & ~1
        lst = self.hits.setdefault(name, [])

        def cb(uc, address, size, ud):
            lst.append(self.m.cyc)
        self.m.uc.hook_add(UC_HOOK_CODE, cb, None, addr, addr + 1)
        return lst

    def run_until(self, t_ms, stop=None):
        m = self.m
        end = int(t_ms * CYC_PER_MS)
        while not m.stopped and m.cyc < end:
            q = m.usart.rx_queue
            if q:
                m.next_event_cyc = q[0][0] if not m.usart.rdbf else m.cyc
            elif m.usart.rdbf:
                m.next_event_cyc = m.cyc
            else:
                m.next_event_cyc = end
            m.step_chunk()
            if stop is not None and stop():
                return True
        return False

    def key(self, name, down):
        self.m.inputs.append((self.m.cyc, name, down))
        self.m.inputs.sort(key=lambda x: (x[0], 0 if not x[2] else 1))


class EmuLink:
    """upload.py transport over the emulated USART1 (115200 8N1: one byte per 10 bit times)."""
    BYTE_CYC = 10 * 1041

    def __init__(self, emu, fault=None):
        self.e = emu
        self.rx_seen = 0          # index into usart.tx_log already consumed
        self.fault = fault        # callable(frame_bytes) -> bytes (to corrupt/drop frames)
        self.sent_frames = 0

    def write(self, data):
        m = self.e.m
        if self.fault is not None:
            data = self.fault(self.sent_frames, bytes(data))
        self.sent_frames += 1
        t = max(m.cyc, m.usart.rx_queue[-1][0] if m.usart.rx_queue else 0) + self.BYTE_CYC
        for i, b in enumerate(data):
            m.usart.rx_queue.append((t + i * self.BYTE_CYC, b, False))

    def read(self, n, timeout):
        m = self.e.m
        end_ms = self.e.ms() + timeout * 1000.0
        log = m.usart.tx_log

        def have():
            return len(log) - self.rx_seen >= n
        if not have():
            self.e.run_until(end_ms, stop=have)
        k = min(n, len(log) - self.rx_seen)
        out = bytes(b for _, b in log[self.rx_seen:self.rx_seen + k])
        self.rx_seen += k
        return out

    def reset_input(self):
        self.rx_seen = len(self.e.m.usart.tx_log)

    def sleep(self, s):
        self.e.run_until(self.e.ms() + s * 1000.0)

    def close(self):
        pass


def main():
    import run_fw
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument('--probe', required=True)
    ap.add_argument('--cpi', type=float, default=1.0)
    ap.add_argument('--stall', action='append', default=[])
    a, rest = ap.parse_known_args()
    if a.cpi != 1.0:
        slow_cpu(a.cpi)
    stalls = [tuple(float(x) for x in s.split(':')) for s in a.stall]

    class Runner(run_fw.Runner):
        def __init__(self, args, sc):
            super().__init__(args, sc)
            self.probe = Probe(self.m, stalls)

        def write_outputs(self):
            with open(a.probe, 'w') as f:
                json.dump(self.probe.result(), f)
            return super().write_outputs()
    run_fw.Runner = Runner
    sys.argv = ['run_fw.py'] + rest
    run_fw.main()


if __name__ == '__main__':
    main()
