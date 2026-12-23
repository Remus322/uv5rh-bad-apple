#!/usr/bin/env python3
"""Bad Apple player firmware tests on the emulator of the CYBER-5RH repository (docs/TESTING.md).

    python test/run_tests.py [--only play,menu_boot,...] [--img badapple.img] [--jobs 4]

Build both variants first:  powershell -ExecutionPolicy Bypass -File fw\\build.ps1 -NoPack   (the player)
                            powershell -ExecutionPolicy Bypass -File fw\\build.ps1 -Stub     (placeholder decoder, raw frames)
CYBER-5RH is expected next to this repository, or where the environment variable CYBER_DIR says.
Outputs: test/out/<test>/ (screenshots, traces, report). Exit code 0 = all passed.

Tests
  tools        encode / replace_audio.py (v1, v2, v3 input, video bytes untouched, CRCs, LED track), the reference packer
               against tools/polysynth.py, and the local checks of tools/upload.py (v3 accepted; v1, v2, damaged BATS3 or
               LED sections, payload CRC refused, exit code 2).
  play         synthetic BAV1 image: title card, frame timing (frame-counter bar in screenshots), natural loop, EXIT
               restart, power knob off. REG_71 / REG_70 must equal the BATS3 stream after EVERY 0.5 ms tick, written in
               this order, at most once; Tone1 never switched off or on while the speaker is on; LEDs on time (PA13 red, PA14 green), off after a stop, flashlight never on;
               all safety rules; no BK4819 access from the main loop during playback.
  play_interp  same with the header flag "interpolate gain" (REG_70 every 250 us).
  play_stub    same with the placeholder decoder and raw frames (skipped if --stub-elf is missing).
  latency      delay from the timer to each register write and its jitter, measured with a fine time step, both modes.
  underrun     the main loop stops filling the music buffer for 0.7 s and for 3 s: click-free fade to silence, one
               underrun each, exact again afterwards.
  exit_burst   EXIT, power knob off in the middle of a dense passage.
  sparse       one long note, then an empty stream without LEDs: no writes without a change.
  knob         power knob: contact bounce ignored, 50 ms switch off. bad_video: undecodable video stream -> upload screen.
  menu_boot    valid image + MENU held at power-on -> upload screen; EXIT -> plays (title card).
  blank        no image -> upload screen, EXIT ignored. bad_header: one header byte flipped. v1_image, v2_image:
               images of older firmware. bad_bats: damaged audio header or LED section.
  upload       tools/upload.py (unchanged code, emulator transport) end to end: probe, ~200 KB image with a
               corrupted frame (NAK + resend) and a lost ACK (resend of an already written chunk), 64 KB block +
               4 KB erases, header written last, NOR == image, then the radio plays it.
  upload_real  tools/upload.py uploads the real-size image; NOR == file; the radio then plays it.
  upload_bad   the radio's own END check (raw protocol frames, past the PC check): wrong payload CRC, v1 / v2
               image, damaged BATS3 header -> fatal, header stays erased (reboot = upload mode); BEGIN oversize -> fatal.
  real         --img (default: badapple.img in the repository root; skipped if missing): first --real-seconds of playback; screenshots
               compared pixel-exact with the reference decoder, music exact at every tick, no underrun, and no frame
               dropped or shown incompletely.
  stress       same with the real video and make_test_image.stress_tone(): both registers in every
               tick (4000 writes/s) + LED track. stress_interp: 6000 writes/s.
--jobs N runs N tests side by side. Options for special builds: --gain-scale N (BA_GAIN_SCALE), --cpi 1.5 (slower CPU model).
"""
import argparse
import contextlib
import io
import json
import os
import re
import struct
import subprocess
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(HERE, 'out')
RUN_FW = os.path.join(HERE, 'emu_harness.py')      # the CYBER-5RH runner + the player probe
sys.dont_write_bytecode = True
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, 'tools'))

import numpy as np                # noqa: E402
import make_test_image as mti    # noqa: E402
import encode                    # noqa: E402

Y0 = 4          # 160x120 letterboxed at y = 4
BAR_ROW = Y0 + 119
GAIN_SCALE = 128    # BA_GAIN_SCALE of the ELF under test
CPI = 1.0           # emulated cycles per instruction
REAL_IMG = os.path.join(ROOT, 'badapple.img')


# ------------------------------------------------------------------ helpers
class Fail(Exception):
    pass


class Skip(Exception):
    pass


def png(path):
    from PIL import Image
    return Image.open(path).convert('RGB')


def bar_len(im):
    n = 0
    while n < 160 and sum(im.getpixel((n, BAR_ROW))) > 600:
        n += 1
    return n


def white_count(im, y0, y1):
    return sum(1 for y in range(y0, y1) for x in range(160) if sum(im.getpixel((x, y))) > 600)


def is_upload_screen(im):
    r, g, b = im.getpixel((9, 63))       # progress bar frame (gray)
    return 90 < r < 160 and abs(r - g) < 12 and abs(r - b) < 12


def is_title(im):
    return white_count(im, 30, 46) > 300 and not is_upload_screen(im)


def parse_trace(path):
    ev = []
    for line in open(path):
        if line.startswith('#'):
            continue
        p = line.split(None, 2)
        ev.append((float(p[0]), p[2].strip()))
    return ev


def run_fw(name, elf, scenario, nor, stalls=()):
    d = os.path.join(OUT, name)
    os.makedirs(d, exist_ok=True)
    sc = os.path.join(d, 'scenario.json')
    with open(sc, 'w') as f:
        json.dump(scenario, f, indent=1)
    norp = os.path.join(d, 'nor_in.bin')
    with open(norp, 'wb') as f:
        f.write(nor)
    probe = os.path.join(d, 'probe.json')
    for f in (probe, os.path.join(d, 'summary.json')):
        if os.path.exists(f):
            os.remove(f)
    cmd = [sys.executable, RUN_FW, '--probe', probe, '--cpi', str(CPI)]
    for a, b in stalls:
        cmd += ['--stall', '%s:%s' % (a, b)]
    cmd += ['--elf', elf, '--script', sc, '--out', d, '--nor-in', norp,
            '--nor-out', os.path.join(d, 'nor_out.bin'), '--chunk', '2000', '--quiet']
    r = subprocess.run(cmd, capture_output=True, text=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
    if not os.path.exists(probe):
        raise Fail('emulator run failed: %s' % r.stderr[-600:])
    summ = json.load(open(os.path.join(d, 'summary.json')))
    return d, summ, json.load(open(probe))


def common_summary_checks(summ, errs, expect_stop='power-off'):
    if summ['error']:
        errs.append('model error: %s' % summ['error'][:300])
    if summ['violations']:
        errs.append('violations: %s' % summ['violations'][:5])
    if summ['nor']['violations']:
        errs.append('NOR violations: %s' % summ['nor']['violations'][:5])
    if summ['unhandled_mmio']:
        errs.append('unhandled MMIO: %s' % summ['unhandled_mmio'][:3])
    sr = summ['stop_reason'] or ''
    if expect_stop and not sr.startswith(expect_stop):
        errs.append('stop reason %r, expected %r' % (sr, expect_stop))
    if summ['lcd']['oob_pixels'] or summ['lcd']['stray_bytes']:
        errs.append('LCD oob/stray bytes')


# ------------------------------------------------------------------ BK4819 trace analysis
def bk_checks(trace, errs):
    """Safety rules over the whole run: nothing that could transmit, speaker switching, Tone1 always running and Tone2
    off while the speaker is on, flashlight."""
    r30 = t30 = None
    r70, word, r72, pb7 = 0, 0, 0, 0
    t_off = None                       # speaker amplifier off since
    toggles = 0
    for t, txt in trace:
        p = txt.split()
        if p[0] == 'W':
            reg, val = int(p[1], 16), int(p[2], 16)
            if reg == 0x36 and val != 0x007F:
                errs.append('%.3f REG_36 = %04X (PA must stay off)' % (t, val))
            elif reg == 0x30:
                if val not in (0x0000, 0x0302, 0x0200, 0xBFF1):   # RX idle (0x0200 -> 0xBFF1) allowed, never TX
                    errs.append('%.3f REG_30 = %04X (only 0x0000 / 0x0302 / RX 0x0200, 0xBFF1 allowed: no TX chain)' % (t, val))
                if pb7:
                    errs.append('%.3f REG_30 changed while PB7 is on' % t)
                r30, t30 = val, t
            elif reg == 0x33 and (val & 0x18):
                errs.append('%.3f REG_33 = %04X drives a TX RF switch' % (t, val))
            elif reg == 0x37 and val not in (0x1D0F, 0x1D00, 0x1F0F):
                errs.append('%.3f REG_37 = %04X' % (t, val))
            elif reg == 0x71:
                word = val
            elif reg == 0x72:
                r72 = val
            elif reg == 0x70:
                if (val ^ r70) & 0x8000:
                    toggles += pb7
                    if not val & 0x8000 and t_off is not None and t - t_off < 20.0:
                        errs.append('%.3f Tone1 switched off %.1f ms after PB7' % (t, t - t_off))
                r70 = val
        elif p[0] == 'PIN' and p[1] == 'PB7_SPK' and p[2] in '01':
            if int(p[2]) != pb7:
                pb7 = int(p[2])
                t_off = None if pb7 else t
                if (word, r70) != (IDLE, IDLE_70):
                    errs.append('%.3f PB7 -> %d with REG_71 = %04X, REG_70 = %04X (not idle)' % (t, pb7, word, r70))
                if pb7 and (r30 != 0x0302 or t - t30 < 15.9):
                    errs.append('%.3f PB7 on %.1f ms after REG_30 = %s (need 0x0302 + 16 ms settle)'
                                % (t, (t - t30) if t30 is not None else -1, r30))
        elif p[0] == 'PIN' and p[1] == 'PF7_FLASHLIGHT' and p[2] == '1':
            errs.append('%.3f flashlight switched on' % t)
        if pb7 and (r72 or not word or not r70 & 0x7F00 or r70 & 0x80FF != 0x8000):
            errs.append('%.3f speaker on with REG_70 = %04X, REG_71 = %04X, REG_72 = %04X (Tone1 must run, Tone2 not)' %
                        (t, r70, word, r72))
        if len(errs) > 40:
            break
    if toggles:
        errs.append('Tone1 enable bit switched %d times while the speaker was on' % toggles)


IDLE, IDLE_70 = 312, 0x8100        # Tone1 at rest: 30 Hz, enabled, gain 1


def leds_on(trace):
    return [(t, x) for t, x in trace if x.startswith(('PIN PA13_TXLED 1', 'PIN PA14_RXLED 1'))]


def expected_regs(tone, n):
    """REG_71, REG_70 after each of the first n 250 us slots (2 per tick): the stream, limited by a ramp of 8 per tick
    from idle at the start, faded to idle by 8 per tick if it does not end there; with interp the gain moves in both
    slots."""
    nt = n // 2 + 2
    m = min(nt, len(tone))
    w, g = np.full(nt, IDLE), np.ones(nt, int)
    w[:m] = tone.word[:m]
    g[:m] = np.minimum(np.clip((tone.gain[:m] * GAIN_SCALE + 64) >> 7, 1, 127), 1 + 8 * np.arange(1, m + 1))
    for k in range(max(m, 1), nt):
        if g[k - 1] == 1:
            break
        w[k], g[k] = w[k - 1], max(1, g[k - 1] - 8)
    a = b = g
    if tone.interp:
        a = (3 * g + np.concatenate([[1], g[:-1]]) + 2) >> 2
        b = (3 * g + np.concatenate([g[1:], [1]]) + 2) >> 2
    gg = np.stack([a, b], 1).reshape(-1)[:n]
    return np.stack([np.repeat(w, 2)[:n], 0x8000 | gg << 8])


def check_stream(probe, trace, tone, errs, info, ignore=()):
    """For every playback in the run: REG_71 and REG_70 after each 250 us slot == the stream; order and number of the
    writes; fade-out after the stop. ignore: absolute ms ranges (provoked underruns). Returns [(t0 ms, end ms)]."""
    cpm = float(probe['cyc_per_ms'])
    wr = [(t, int(p[1], 16) - 0x71, int(p[2], 16)) for t, p in ((t, x.split()) for t, x in trace)
          if p[0] == 'W' and p[1] in ('70', '71')]                  # register index: 0 = REG_71, -1 = REG_70
    segs = []
    for i, (cyc, t0) in enumerate(probe['starts']):
        b0 = probe['tmr_t0_cyc'] / cpm + t0
        nxt = [c / cpm for c in probe['stops'] if c > cyc]
        end = nxt[0] if nxt else trace[-1][0]
        limit = probe['starts'][i + 1][0] / cpm if i + 1 < len(probe['starts']) else 1e12
        segs.append((b0, end))
        n = max(0, int((end - b0) * 4))                             # complete slots before the stop
        got = np.full((2, n), -1)
        cnt = np.zeros((2, n), int)
        lat = 0.0
        last_slot = last_reg = None
        for t, r, v in wr:
            k = int(np.floor((t - b0) * 4 + 0.008))                 # +2 us: the trace has 1 us resolution
            if 0 <= k < n:
                got[r, k] = v
                cnt[r, k] += 1
                lat = max(lat, t - b0 - k / 4.0)
                if last_slot == k and (last_reg, r) != (0, -1):
                    errs.append('playback %d slot %d: REG_70 written before REG_71' % (i, k))
                last_slot, last_reg = k, r
        # with interp the idle tick before tick 0 already moves towards it in its second half
        if any(cyc / cpm < t < b0 - 0.002 and not (tone.interp and r == -1 and t > b0 - 0.252) for t, r, _ in wr):
            errs.append('playback %d: tone register written before tick 0' % i)
        for r, idle in ((0, IDLE), (1, IDLE_70)):                   # hold the last written value; idle before tick 0
            idx = np.maximum.accumulate(np.where(got[r] >= 0, np.arange(n), -1)) if n else got[r]
            got[r] = np.where(idx >= 0, got[r][np.maximum(idx, 0)], idle) if n else got[r]
        want = expected_regs(tone, n)
        bad = (got != want).any(0)
        tms = b0 + np.arange(n) / 4.0
        for a, b in ignore:
            bad &= ~((tms >= a) & (tms < b))
        if bad.any():
            k = int(np.argmax(bad))
            errs.append('playback %d: %d of %d slots differ from the stream, first tick %.1f: REG_71, 70 = %s, expected %s'
                        % (i, bad.sum(), n, k / 2, ['%04X' % x for x in got[:, k]], ['%04X' % x for x in want[:, k]]))
        if cnt.size and cnt.max() > 1:
            errs.append('playback %d: a register was written %d times in one slot' % (i, cnt.max()))
        info.append('playback %d: %d ticks%s %s; %d register writes (%.0f/s), last write of a slot at most %.2f ms after '
                    'the timer' % (i, n // 2, ' (interpolated gain)' if tone.interp else '',
                                   ('all equal to the stream' + (' outside the underruns' if ignore else ''))
                                   if not bad.any() else 'NOT equal', cnt.sum(), cnt.sum() * 4000.0 / max(n, 1), lat))
        # after the stop: gain down by <= 8 per write, idle within 10.5 ms, nothing more until the next start
        if nxt:
            g, last = None, {0: IDLE, -1: IDLE_70}
            for t, r, v in wr:
                if t <= end + 10.5:
                    if r == -1:
                        x = v >> 8 & 0x7F
                        if g is not None and t > end + 1.1 and not 0 <= g - x <= 8:
                            errs.append('playback %d: fade-out step %d -> %d' % (i, g, x))
                        g = x
                    last[r] = v
                elif t < min(limit, end + 24.0):         # the teardown after a power-off comes later
                    errs.append('playback %d: REG_%X = %04X written %.1f ms after the stop' % (i, 0x71 + r, v, t - end))
            if last != {0: IDLE, -1: IDLE_70}:
                errs.append('playback %d: tone registers %s left 10.5 ms after the stop, not idle' % (i, last))
    if not segs:
        errs.append('playback never started')
    if probe['main_bus']:
        errs.append('%d BK4819 accesses from the main loop while the interrupt owned the bus' % probe['main_bus'])
    return segs


def check_leds(trace, segs, leds, errs, info, ignore=()):
    """LED pins 0.95 ms after every millisecond of every playback == the last event; off 10 ms after each stop."""
    pins = {}
    for pin, name in ((0, 'PA13_TXLED'), (1, 'PA14_RXLED')):
        ev = [(t, int(x.split()[2])) for t, x in trace if x.startswith('PIN %s ' % name) and x.split()[2] in '01']
        pins[pin] = (np.array([-1.0] + [t for t, _ in ev]), np.array([0] + [v for _, v in ev]))
    tev = np.array([-1] + [e[0] for e in leds])
    wrong = checked = 0
    for i, (b0, end) in enumerate(segs):
        ms = np.arange(max(0, int(end - b0)))
        at = b0 + ms + 0.95
        keep = np.ones(len(ms), bool)
        for a, b in ignore:
            keep &= ~((at >= a) & (at < b))
        k = np.searchsorted(tev, ms, 'right') - 1
        for pin in (0, 1):
            t, v = pins[pin]
            got = v[np.searchsorted(t, at, 'right') - 1]
            want = np.array([0] + [e[1 + pin] for e in leds])[k]
            bad = (got != want) & keep
            checked += int(keep.sum())
            wrong += int(bad.sum())
            if bad.any():
                errs.append('playback %d: %s LED wrong for %d ms, first at %d ms' %
                            (i, ('red', 'green')[pin], bad.sum(), ms[np.argmax(bad)]))
            if v[np.searchsorted(t, end + 10.0, 'right') - 1]:
                errs.append('playback %d: %s LED still on 10 ms after the stop' % (i, ('red', 'green')[pin]))
    info.append('LEDs: %d events per playback, %d states checked, %d wrong (each event < 1 ms late)' %
                (len(leds), checked, wrong))


def no_underrun(probe, errs, info):
    info.append('music buffer: never below %s of 2048 B' % probe['min_fill'])
    if probe['underruns']:
        errs.append('%d underruns, %d ticks lost' % (probe['underruns'], probe['lost_ticks']))


def check_frames(probe, errs, info, fps=30.0):
    """No frame dropped or shown incompletely; margin = how long before its due time a frame was decoded (the time
    left over from drawing the frame before it and decoding this one)."""
    cpm = float(probe['cyc_per_ms'])
    for i, p in enumerate(probe['passes']):
        m = []
        if i < len(probe['starts']):
            b0 = probe['tmr_t0_cyc'] / cpm + probe['starts'][i][1]
            m = [(b0 + int(k * 1000 / fps + 1e-6) - c / cpm, k) for k, c in enumerate(p['decoded_cyc'][:p['frames']]) if k]
        info.append('playback %d: %d frames, %d dropped, %d not completely drawn before the next one; %s' %
                    (i, p['frames'], p['dropped'], p['incomplete'],
                     'worst margin %.1f ms of %.1f (frame %d), median %.1f ms' %
                     (min(m)[0], 1000 / fps, min(m)[1], sorted(m)[len(m) // 2][0]) if m else 'no margin measured'))
        if p['dropped'] or p['incomplete']:
            errs.append('playback %d: late frames [frame, bytes of 8 pixels missing] %s' % (i, p['late_frames'][:20]))


# ------------------------------------------------------------------ tests
def t_play(elf, codec, name, interp=False):
    leds = mti.play_leds(8300)
    img, tr, n = mti.build_image(codec, 8, 30, tone=mti.play_tone(8000, interp), leds=mti.pack_leds(leds))
    nor = mti.make_nor(img)
    shots = [1500] + list(range(3300, 5400, 100)) + [7000, 10500, 12000, 13600, 14450]
    sc = {'name': name, 'duration_ms': 16000, 'events':
          [{'t_ms': t, 'screenshot': 's%05d' % t, 'settle_ms': 0, 'max_wait_ms': 0} for t in shots] +
          [{'t_ms': 14000, 'key': 'EXIT', 'action': 'press', 'hold_ms': 100},
           {'t_ms': 15200, 'key': 'POWER', 'action': 'press'}]}
    d, summ, probe = run_fw(name, elf, sc, nor)
    errs = []
    common_summary_checks(summ, errs)
    trace = parse_trace(os.path.join(d, 'trace_bk4819.txt'))
    bk_checks(trace, errs)
    info = []
    segs = check_stream(probe, trace, tr, errs, info)
    check_leds(trace, segs, leds, errs, info)
    no_underrun(probe, errs, info)
    if len(segs) != 3:
        raise Fail('; '.join(errs + ['%d playbacks, expected 3 (start, loop, EXIT)' % len(segs)]))
    t0, t0b, t0c = (a for a, _ in segs)
    video_ms = n * 1000.0 / 30
    info.append('t0 %.1f ms, loop restart %.1f ms (end+hold = %.1f), EXIT restart %.1f ms' %
                (t0, t0b, t0 + video_ms + 2000, t0c))
    if not (t0 + video_ms + 1990 <= t0b <= t0 + video_ms + 2100):
        errs.append('natural loop restart at %s, expected ~%.1f' % (t0b, t0 + video_ms + 2000))
    if not (14000 <= t0c <= 14100):
        errs.append('EXIT restart at %s, expected 14000..14100' % t0c)
    # frames
    fps = 30.0
    frames_ok = 0
    for s in summ['screenshots']:
        tcap = s['t_cap_ms']
        im = png(os.path.join(d, s['file']))
        if s['name'] == 's01500':
            if not is_title(im):
                errs.append('no title card at 1500 ms')
            continue
        base = t0
        for tb in (t0b, t0c):
            if tcap >= tb:
                base = tb
        el = tcap - base
        if el < 0:
            continue
        kf = min(int(el * fps / 1000.0), n - 1)
        L = bar_len(im)
        exp_lo, exp_hi = (kf - 2) % 161, kf % 161
        ok = (exp_lo <= L <= exp_hi) if exp_lo <= exp_hi else (L >= exp_lo or L <= exp_hi)
        if not ok:
            errs.append('screenshot %s (t=%.1f, +%.1f ms): frame bar %d, expected frame %d (-2..0)' %
                        (s['file'], tcap, el, L, kf))
        else:
            frames_ok += 1
    info.append('%d screenshots show the right frame (frame-counter bar)' % frames_ok)
    # power off sequence: PB7 off then PF6 released at the end
    tail = [x for x in trace if x[0] >= 15200]
    if not any(x[1] == 'PIN PF6 0' for x in tail):
        errs.append('power latch not released after the knob')
    return errs, info


def v1_image():
    """An image in the format of player firmware v1.x (8-byte note events; the content does not matter here)."""
    return mti.build_image('bav1', 4, 30, audio=b'\0' * 16, version=1)[0]


def real_image(stress, interp=False):
    """(image, video stream, geometry, Tone, LED events): the image under test (--img, default badapple.img), or
    (stress) its video with make_test_image.stress_tone() and an LED change every 109 ms."""
    import replace_audio
    if not os.path.isfile(REAL_IMG):
        raise Skip('no %s: give --img FILE' % REAL_IMG)
    with open(REAL_IMG, 'rb') as f:
        img = f.read()
    d = encode.parse_image(img)
    if stress:
        n_ms = int(d['frame_count'] * 1000 * d['fps_den'] / d['fps_num'])
        leds = [(t, i & 1, i >> 1 & 1) for i, t in enumerate(range(0, n_ms, 109))] + [(n_ms, 0, 0)]
        img = replace_audio.replace_audio(img, mti.pack3(mti.stress_tone(n_ms, interp=interp)), mti.pack_leds(leds))
        d = encode.parse_image(img)
    elif d['version'] != 3:
        raise Skip('%s is still a version %d image' % (REAL_IMG, d['version']))
    raw = struct.unpack_from('<%dI' % (d['led_len'] // 4), img, d['led_off'])
    leds = [(e & 0xFFFFFF, e >> 24 & 1, e >> 25 & 1) for e in raw]
    return (img, img[d['video_off']:d['video_off'] + d['video_len']],
            (d['width'], d['height'], d['fps_num'], d['fps_den'], d['frame_count']),
            mti.unpack3(img[d['audio_off']:d['audio_off'] + d['audio_len']]), leds)


def t_real(elf, seconds, name):
    import vcodec
    img, video, (w, h, fn, fd, n), tr, leds = real_image(name.startswith('stress'), name.endswith('interp'))
    seconds = min(seconds, n * fd / fn + 1)
    shots = [1500] + [int(3000 + i * seconds * 1000 / 12) for i in range(12)]
    end = 3000 + seconds * 1000
    sc = {'name': name, 'duration_ms': end + 600, 'events':
          # captured once the LCD has been quiet for 2 ms: never in the middle of a redraw
          [{'t_ms': t, 'screenshot': 's%06d' % t, 'settle_ms': 2, 'max_wait_ms': 60} for t in shots] +
          [{'t_ms': end, 'key': 'POWER', 'action': 'press'}]}
    d, summ, probe = run_fw(name, elf, sc, mti.make_nor(img))
    errs = []
    common_summary_checks(summ, errs)
    trace = parse_trace(os.path.join(d, 'trace_bk4819.txt'))
    bk_checks(trace, errs)
    info = ['%d bytes, %d frames %dx%d @ %d/%d fps, %.1f s of music, %d LED events, %.0f s emulated' %
            (len(img), n, w, h, fn, fd, len(tr) / 2000.0, len(leds), seconds)]
    segs = check_stream(probe, trace, tr, errs, info)
    if not segs:
        return errs, info
    check_leds(trace, segs, leds, errs, info)
    no_underrun(probe, errs, info)
    check_frames(probe, errs, info, fn / fd)
    t0 = segs[0][0]
    # screenshots vs the reference decoder (tools/vcodec.py, bit-exact with vdec.c)
    need = {}
    for s_ in summ['screenshots']:
        if s_['name'] == 's001500':
            continue
        k = int((s_['t_cap_ms'] - t0) * fn / (fd * 1000.0))
        need[s_['file']] = min(k, n - 1)
    ref = {}
    kmax = max(need.values()) if need else 0
    for k, (fr, _rc) in enumerate(vcodec.decode(video, w, h)):
        if k > kmax:
            break
        if any(k0 - 3 <= k <= k0 for k0 in need.values()):
            ref[k] = np.array(fr, dtype=np.uint8)
    x0, y0 = (160 - w) // 2, (128 - h) // 2
    match = 0
    for f, k in sorted(need.items()):
        im = np.array(png(os.path.join(d, f)))[y0:y0 + h, x0:x0 + w].sum(axis=2) > 384
        best = min(((int((im != ref[j]).sum()), j) for j in range(k - 3, k + 1) if j in ref), default=(None, None))
        if best[0] == 0:
            match += 1
        else:
            errs.append('%s: panel != reference frames %d..%d (best: frame %s, %s pixels differ)' %
                        (f, k - 3, k, best[1], best[0]))
    info.append('%d/%d screenshots are pixel-exact reference-decoder frames (expected frame -3..0)' %
                (match, len(need)))
    if not is_title(png(os.path.join(d, 's001500.png'))):
        errs.append('no title card')
    return errs, info


def dense_image(ms=8000, interp=False, rests=False):
    """Synthetic video with the worst-case stream and an LED change every 40 ms. rests: every third tick is a rest."""
    tone = mti.stress_tone(ms + 600, interp=interp)
    if rests:
        tone.word[::3], tone.gain[::3] = IDLE, 1
    leds = [(t, i & 1, i >> 1 & 1) for i, t in enumerate(range(0, ms, 40))]
    img, _, n = mti.build_image('bav1', ms // 1000, 30, tone=tone, leds=mti.pack_leds(leds))
    return img, tone, leds


def gain_timeline(trace):
    return [(t, int(x.split()[2], 16) >> 8 & 0x7F) for t, x in trace if x.startswith('W 70 ')]


def t_underrun(elf):
    img, tone, leds = dense_image()
    stalls = [(3500, 4200), (5200, 8200)]
    sc = {'name': 'underrun', 'duration_ms': 11000, 'events': [{'t_ms': 10000, 'key': 'POWER', 'action': 'press'}]}
    d, summ, probe = run_fw('underrun', elf, sc, mti.make_nor(img), stalls)
    errs, info = [], []
    common_summary_checks(summ, errs)
    trace = parse_trace(os.path.join(d, 'trace_bk4819.txt'))
    bk_checks(trace, errs)
    gl = gain_timeline(trace)
    ranges = []
    for a, b in stalls:
        # first moment at gain 1 with nothing louder until the data comes back
        loud = max([t for t, g in gl if t < b and g > 1])
        quiet = next((t for t, g in gl if t > loud and t < b), None)
        if quiet is None:
            errs.append('stall %d..%d ms: never idle' % (a, b))
            continue
        fade = [g for t, g in gl if quiet - 40 < t <= quiet]       # the last falling run: steps of 8 down to 1
        k = len(fade) - 1
        while k and 0 < fade[k - 1] - fade[k] <= 8:
            k -= 1
        if fade[k] <= 8 * (len(fade) - k - 2):
            errs.append('stall %d..%d ms: fade %s' % (a, b, fade[k:]))
        words = [int(x.split()[2], 16) for t, x in trace if x.startswith('W 71 ') and quiet + 0.003 < t < b]
        if words != [IDLE]:
            errs.append('stall %d..%d ms: tone words %s while idle' % (a, b, words[:4]))
        back = next(t for t, g in gl if t >= b)
        ranges.append((quiet - 8.6, back + 8.6))
        info.append('stall %d..%d ms: fade %s, silent from %.1f ms, music back %.1f ms after the data' %
                    (a, b, fade[k:], quiet, back - b))
        if back - b > 40 or not a + 380 < quiet < a + 440:
            errs.append('stall %d..%d ms: silent at %.1f, back at %.1f ms' % (a, b, quiet, back))
    segs = check_stream(probe, trace, tone, errs, info, ignore=ranges)
    # 16 buffered LED events = 640 ms
    check_leds(trace, segs, leds, errs, info, ignore=[(a + 600, b + 40) for a, b in stalls])
    info.append('%d underruns, %d ticks lost' % (probe['underruns'], probe['lost_ticks']))
    if probe['underruns'] != len(stalls):
        errs.append('%d underruns counted, expected %d' % (probe['underruns'], len(stalls)))
    return errs, info


def t_exit_burst(elf):
    img, tone, leds = dense_image(interp=True, rests=True)
    exits = [3900, 5033, 6071, 7119]
    sc = {'name': 'exit_burst', 'duration_ms': 9500, 'events':
          [{'t_ms': t, 'key': 'EXIT', 'action': 'press', 'hold_ms': 60} for t in exits] +
          [{'t_ms': 8537, 'key': 'POWER', 'action': 'press'}]}
    d, summ, probe = run_fw('exit_burst', elf, sc, mti.make_nor(img))
    errs, info = [], []
    common_summary_checks(summ, errs)
    trace = parse_trace(os.path.join(d, 'trace_bk4819.txt'))
    bk_checks(trace, errs)
    segs = check_stream(probe, trace, tone, errs, info)
    check_leds(trace, segs, leds, errs, info)
    no_underrun(probe, errs, info)
    if len(segs) != len(exits) + 1:
        errs.append('%d playbacks, expected %d' % (len(segs), len(exits) + 1))
    gl = gain_timeline(trace)
    loud = [[g for t, g in gl if t <= end][-1] for _, end in segs]
    info.append('gain at the moment of each stop: %s' % loud)
    if max(loud, default=0) < 60:
        errs.append('every stop hit a quiet moment: the test proves nothing')
    return errs, info


def t_sparse(elf):
    """No minimum change rate: a stream with one note in 8.6 s, and an empty one without LEDs (silent image)."""
    errs, info = [], []
    w, g = np.full(17200, IDLE), np.ones(17200, int)
    w[3000:11000], g[3000:11000] = 9000, 16
    for what, tone in (('one note', mti.Tone(w, g)), ('empty stream', mti.Tone([], []))):
        img, _, _ = mti.build_image('bav1', 8, 30, tone=tone)
        sc = {'name': 'sparse', 'duration_ms': 14500, 'events': [{'t_ms': 14000, 'key': 'POWER', 'action': 'press'}]}
        d, summ, probe = run_fw('sparse', elf, sc, mti.make_nor(img))
        e, i = [], []
        common_summary_checks(summ, e)
        trace = parse_trace(os.path.join(d, 'trace_bk4819.txt'))
        bk_checks(trace, e)
        segs = check_stream(probe, trace, tone, e, i)
        check_frames(dict(probe, passes=probe['passes'][:1]), e, i)
        if len(segs) != 2 or probe['underruns'] or leds_on(trace):
            e.append('%d playbacks (expected 2), %d underruns, LEDs %s' % (len(segs), probe['underruns'], leds_on(trace)[:2]))
        errs += ['%s: %s' % (what, x) for x in e]
        info += ['%s: %s' % (what, x) for x in i]
    return errs, info


def t_latency(elf):
    """Delay from the TMR6 overflow to the end of each register frame, in steps of 8 instructions, while the video
    decodes and draws. The jitter is what matters: the chip must see every value at the same delay."""
    import emu_harness as eh
    if CPI != 1.0:
        eh.slow_cpu(CPI)
    errs, info = [], []
    for interp in (False, True):
        img, tone, n = mti.build_image('bav1', 8, 30, tone=mti.play_tone(8000, interp),
                                       leds=mti.pack_leds(mti.play_leds(8300)))
        e = eh.Emu(elf, mti.make_nor(img))
        pr = eh.Probe(e.m)
        e.run_until(2800)
        while not pr.starts:
            e.run_until(e.ms() + 1)
        b0 = e.m.tmr6.t0 / eh.CYC_PER_MS + pr.starts[0][1]
        res = {}
        mode = 'interpolated gain' if interp else 'plain'
        for what, at in (('both values', 500), ('only the gain', 1310), ('only the word', 1610), ('note/rest', 1905)):
            e.run_until(b0 + at)
            chunk, e.m.chunk = e.m.chunk, 8
            e.run_until(e.ms() + 0.6)          # the last coarse step may have ended inside an interrupt
            k0 = len(e.m.rf_trace)
            e.run_until(b0 + at + 40)
            e.m.chunk = chunk
            part = {}
            for c, _, txt in e.m.rf_trace[k0:]:
                p = txt.split()
                if p[0] == 'W':
                    part.setdefault(p[1], []).append((c - e.m.tmr6.t0) % (eh.CYC_PER_MS // 4) / 120.0)
            for r, v in part.items():
                res.setdefault(r, []).extend(v)
            info.append('%s, %s: %s' % (mode, what, ', '.join('REG_%s %.2f..%.2f us (%d writes)' % (
                r, min(v), max(v), len(v)) for r, v in sorted(part.items(), reverse=True))))
        for r, v in sorted(res.items(), reverse=True):
            j = max(v) - min(v)
            info.append('%s: REG_%s jitter %.2f us over %d writes' % (mode, r, j, len(v)))
            if j > 1.0:
                errs.append('%s: REG_%s jitter %.2f us' % (mode, r, j))
    return errs, info


def t_bad_video(elf):
    """Valid header and CRCs, but the video stream cannot be decoded: upload screen, speaker off, knob works."""
    good, tone, n = mti.build_image('bav1', 4, 30, leds=mti.pack_leds(mti.play_leds(4300)))
    d0 = encode.parse_image(good)
    audio = good[d0['audio_off']:d0['audio_off'] + d0['audio_len']]
    video = good[d0['video_off']:d0['video_off'] + d0['video_len']]
    errs, info = [], []
    for what, v in (('wrong codec version', b'BV\x02\x00' + video[4:]), ('no video', b'')):
        img = mti.assemble_image(160, 120, 30, 1, n, v, audio, leds=mti.pack_leds([(0, 1, 1)]))
        sc = {'name': 'bad_video', 'duration_ms': 6000, 'events': [{'t_ms': 1500, 'screenshot': 'title', 'settle_ms': 30},
              {'t_ms': 4000, 'screenshot': 'upload', 'settle_ms': 30}, {'t_ms': 4500, 'key': 'POWER', 'action': 'press'}]}
        d, summ, probe = run_fw('bad_video', elf, sc, mti.make_nor(img))
        e = []
        common_summary_checks(summ, e)
        trace = parse_trace(os.path.join(d, 'trace_bk4819.txt'))
        bk_checks(trace, e)
        if not is_title(png(os.path.join(d, 'title.png'))) or not is_upload_screen(png(os.path.join(d, 'upload.png'))):
            e.append('expected the title card, then the upload screen')
        if probe['starts'] or leds_on(trace) or trace[-1][0] > 4700:
            e.append('starts %s, LEDs %s, off at %.0f ms' % (probe['starts'], leds_on(trace)[:2], trace[-1][0]))
        spk = [x.split()[2] == '1' for t, x in trace if x.startswith('PIN PB7_SPK') and t < 4000]
        if not spk or spk[-1]:
            e.append('speaker still on in upload mode')
        errs += ['%s: %s' % (what, x) for x in e]
        info.append('%s: upload screen, speaker off, switched off at %.0f ms' % (what, trace[-1][0]))
    return errs, info


def t_knob(elf):
    """Power knob: contact bounce of up to 40 ms is ignored at any moment, 50 ms switch the radio off."""
    img, tone, n = mti.build_image('bav1', 8, 30)
    bounce = [(3300 + 137 * i + i / 3.0, (3, 8, 20, 40)[i % 4]) for i in range(30)]
    sc = {'name': 'knob', 'duration_ms': 9000, 'events':
          [{'t_ms': t, 'key': 'POWER', 'action': 'press', 'hold_ms': h} for t, h in bounce] +
          [{'t_ms': 7900, 'key': 'POWER', 'action': 'press'}]}
    d, summ, probe = run_fw('knob', elf, sc, mti.make_nor(img))
    errs = []
    common_summary_checks(summ, errs)
    trace = parse_trace(os.path.join(d, 'trace_bk4819.txt'))
    bk_checks(trace, errs)
    off = [c / float(probe['cyc_per_ms']) for c in probe['stops']]
    if len(off) != 1 or not 7949 <= off[0] <= 7990:
        errs.append('music stopped at %s ms, expected once, 50 ms after 7900' % off)
    return errs, ['%d bounces of 3..40 ms ignored; music stopped %.0f ms after the knob' % (len(bounce), off[0] - 7900)]


def t_menu_boot(elf):
    img, tr, n = mti.build_image('bav1', 4, 30)
    sc = {'name': 'menu_boot', 'duration_ms': 6000, 'events': [
        {'t_ms': 0, 'key': 'MENU', 'action': 'press', 'hold_ms': 900},
        {'t_ms': 1500, 'screenshot': 'upload', 'settle_ms': 30},
        {'t_ms': 2000, 'key': 'EXIT', 'action': 'press', 'hold_ms': 100},
        {'t_ms': 3000, 'screenshot': 'after_exit', 'settle_ms': 30},
        {'t_ms': 5500, 'key': 'POWER', 'action': 'press'}]}
    d, summ, probe = run_fw('menu_boot', elf, sc, mti.make_nor(img))
    errs = []
    common_summary_checks(summ, errs)
    if not is_upload_screen(png(os.path.join(d, 'upload.png'))):
        errs.append('MENU at power-on did not show the upload screen')
    if not is_title(png(os.path.join(d, 'after_exit.png'))):
        errs.append('EXIT in upload mode (valid video) did not start playback')
    if summ['nor']['pp'] or summ['nor']['se']:
        errs.append('NOR written without an upload')
    trace = parse_trace(os.path.join(d, 'trace_bk4819.txt'))
    bk_checks(trace, errs)
    return errs, ['upload screen with MENU held; EXIT -> title card']


def t_upload_screen(elf, name, nor):
    sc = {'name': name, 'duration_ms': 4000, 'events': [
        {'t_ms': 1500, 'screenshot': 'upload', 'settle_ms': 30},
        {'t_ms': 2000, 'key': 'EXIT', 'action': 'press', 'hold_ms': 100},
        {'t_ms': 3000, 'screenshot': 'after_exit', 'settle_ms': 30},
        {'t_ms': 3500, 'key': 'POWER', 'action': 'press'}]}
    d, summ, probe = run_fw(name, elf, sc, nor)
    errs = []
    common_summary_checks(summ, errs)
    for s in ('upload', 'after_exit'):
        if not is_upload_screen(png(os.path.join(d, s + '.png'))):
            errs.append('%s: not the upload screen' % s)
    trace = parse_trace(os.path.join(d, 'trace_bk4819.txt'))
    if any(x[1].startswith('PIN PB7_SPK 1') for x in trace) or leds_on(trace):
        errs.append('speaker or LED on in upload mode')
    im = png(os.path.join(d, 'upload.png'))        # last text line: 25 characters (old video) or 18 (none)
    old = any(sum(im.getpixel((x, y))) > 200 for x in range(20) for y in range(116, 124))
    if old != (name in ('v1_image', 'v2_image')):
        errs.append('the "old video" hint is %s' % ('shown' if old else 'missing'))
    return errs, ['upload screen%s, EXIT ignored (no valid video)' % (' with the "old video" hint' if old else '')]


def bats_variants(img):
    """Images with a damaged BATS3 header or LED section but correct CRCs: name -> image."""
    d = encode.parse_image(img)
    a = img[d['audio_off']:d['audio_off'] + d['audio_len']]
    v = img[d['video_off']:d['video_off'] + d['video_len']]

    def make(audio=a, leds=b''):
        return mti.assemble_image(d['width'], d['height'], d['fps_num'], d['fps_den'], d['frame_count'], v, audio, leds=leds)
    out = {'magic': make(b'BATS' + a[4:]), 'tick rate': make(a[:4] + struct.pack('<H', 1000) + a[6:]),
           'flags': make(a[:6] + b'\2\0' + a[8:]), 'tick count': make(a[:8] + struct.pack('<I', len(a)) + a[12:]),
           'stream length': make(a[:-5]), 'too short': make(a[:12]), 'LED length': make(leds=b'\0' * 6)}
    x = bytearray(make(leds=b'\0' * 8))
    struct.pack_into('<I', x, 44, len(x) - 4)                 # LED section runs past the end of the image
    struct.pack_into('<I', x, 60, zlib.crc32(bytes(x[:60])) & 0xFFFFFFFF)
    out['LED offset'] = bytes(x)
    return out


def t_bad_bats(elf, img):
    errs, info = [], []
    for k, x in bats_variants(img).items():
        e, i = t_upload_screen(elf, 'bad_bats', mti.make_nor(x))
        errs += ['%s: %s' % (k, m) for m in e]
        info += ['%s: %s' % (k, m) for m in i]
    return errs, info


def emu_upload(elf, nor, img, fault=None, lose_ack_frame=None, retries=5):
    import emu_harness as eh
    import upload as up
    e = eh.Emu(elf, nor)
    e.run_until(800)
    link = eh.EmuLink(e, fault)
    if lose_ack_frame is not None:
        orig = link.read
        state = {'done': False}

        def read(n, timeout):
            r = orig(n, timeout)
            if not state['done'] and link.sent_frames == lose_ack_frame + 1:
                state['done'] = True
                return b''          # the ACK of frame #lose_ack_frame never reaches the PC
            return r
        link.read = read

    class W:
        def __init__(self):
            self.s = ''

        def write(self, x):
            self.s += x

        def flush(self):
            pass
    w = W()
    res = None
    err = None
    try:
        res = up.upload(link, img, retries, out=w, clock=lambda: e.ms() / 1000.0)
    except up.UploadError as ex:
        err = str(ex)
    return e, link, res, err, w.s


def t_upload(elf):
    import emu_harness as eh
    import upload as up
    errs, info = [], []
    img, tr, n = mti.build_image('bav1', 4, 30, pad=200000)
    nor = mti.make_nor(None)
    # probe
    e = eh.Emu(elf, nor)
    e.run_until(800)
    link = eh.EmuLink(e)
    mx = up.hello(link, 2)
    if mx != 0x1F0000 - 0x010000:
        errs.append('HELLO max bytes %d' % mx)
    info.append('probe: BAPL1 %d' % mx)
    # full upload with faults: frame index 5 (DATA #3) damaged once, the ACK of DATA #10 lost once
    hit = {'done': False}

    def fault(i, data):
        if i == 5 and not hit['done']:
            hit['done'] = True
            b = bytearray(data)
            b[100] ^= 0x55
            return bytes(b)
        return data
    e, link, res, err, log = emu_upload(elf, nor, img, fault=fault, lose_ack_frame=13)
    with open(os.path.join(OUT, 'upload_log.txt'), 'w') as f:
        f.write(log + '\n' + (err or ''))
    if err:
        raise Fail('upload failed: %s' % err)
    info.append('upload of %d bytes OK in %.1f s simulated, %d resent frames (1 NAK, 1 lost ACK expected)'
                % (len(img), e.ms() / 1000.0, res))
    if res != 2:
        errs.append('expected 2 resends, got %d' % res)
    m = e.m
    if bytes(m.nor.mem[0x10000:0x10000 + len(img)]) != img:
        errs.append('NOR content != image')
    if bytes(m.nor.mem[:0x10000]) != bytes(nor[:0x10000]) or bytes(m.nor.mem[0x1F0000:]) != bytes(nor[0x1F0000:]):
        errs.append('NOR outside the video window changed')
    bad = eh.nor_window_problems(m.nor)
    if bad:
        errs.append('NOR window: %s' % bad[:3])
    ops = [o for _, o in m.nor.ops]
    be = [o for o in ops if o.startswith('BE ')]
    se = [o for o in ops if o.startswith('SE ')]
    info.append('NOR ops: %d block erases %s, %d sector erases, %d page programs'
                % (len(be), [o.split()[1] for o in be], len(se), sum(1 for o in ops if o.startswith('PP '))))
    if [o.split()[1] for o in be] != ['010000', '020000', '030000']:
        errs.append('block erases %s' % be)
    last_pp = [o for o in ops if o.startswith('PP ')][-1]
    if not last_pp.startswith('PP 010000 len=64'):
        errs.append('header not programmed last (last PP: %s)' % last_pp[:30])
    if any(o.startswith('PP 010000 ') for o in ops[:-1] if o.startswith('PP ')):
        errs.append('header area programmed before END')
    # the radio then plays: title card
    e.run_until(e.ms() + 2000)
    from PIL import Image
    im = Image.frombytes('RGB', (160, 128), m.lcd.rgb_bytes())
    im.save(os.path.join(OUT, 'upload_after.png'))
    if not is_title(im):
        errs.append('no title card after the upload')
    if m.violations:
        errs.append('violations: %s' % m.violations[:3])
    return errs, info


def t_upload_real(elf):
    """Upload the release image (or, while that is an older version, the stress image) with tools/upload.py over the emulated
    K1 link, then check the radio plays it."""
    import emu_harness as eh
    errs, info = [], []
    try:
        img = real_image(False)[0]
    except Skip:
        img = real_image(True)[0]
    nor = mti.make_nor(None)
    e, link, res, err, log = emu_upload(elf, nor, img)
    with open(os.path.join(OUT, 'upload_real_log.txt'), 'w') as f:
        f.write(log + '\n' + (err or ''))
    if err:
        raise Fail('upload failed: %s' % err)
    m = e.m
    info.append('%d bytes uploaded in %.1f s simulated (115200 baud), %d resends; %s' %
                (len(img), e.ms() / 1000.0 - 0.8, res, log.strip().splitlines()[-1][:60]))
    if bytes(m.nor.mem[0x10000:0x10000 + len(img)]) != img:
        errs.append('NOR content != image')
    if bytes(m.nor.mem[:0x10000]) != bytes(nor[:0x10000]) or bytes(m.nor.mem[0x1F0000:]) != bytes(nor[0x1F0000:]):
        errs.append('NOR outside the video window changed')
    if eh.nor_window_problems(m.nor):
        errs.append('NOR window problems: %s' % eh.nor_window_problems(m.nor)[:3])
    e.run_until(e.ms() + 1500)
    from PIL import Image
    im = Image.frombytes('RGB', (160, 128), m.lcd.rgb_bytes())
    im.save(os.path.join(OUT, 'upload_real_after.png'))
    if not is_title(im):
        errs.append('no title card after the upload')
    return errs, info


def raw_upload(elf, img):
    """BEGIN / DATA / END frames without upload.py's own check of the file. Returns (Emu, link, error text)."""
    import emu_harness as eh
    import upload as up
    e = eh.Emu(elf, mti.make_nor(None))
    e.run_until(800)
    link = eh.EmuLink(e)
    try:
        up.hello(link, 1)
        up.transact(link, up.CMD_BEGIN, struct.pack('<I', len(img)), up.T_BEGIN, 1, 'BEGIN')
        for off in range(0, len(img), up.CHUNK):
            up.transact(link, up.CMD_DATA, struct.pack('<I', off) + img[off:off + up.CHUNK], up.T_DATA, 1, 'DATA')
        up.transact(link, up.CMD_END, b'', up.T_END, 1, 'END')
    except up.UploadError as ex:
        return e, link, str(ex)
    return e, link, None


def t_upload_bad(elf):
    import emu_harness as eh
    import upload as up
    from PIL import Image
    errs, info = [], []
    good = mti.build_image('bav1', 4, 30)[0]
    cases = {'payload CRC': mti.build_image('bav1', 4, 30, bad_pcrc=True)[0],
             'version 1': mti.build_image('bav1', 4, 30, audio=b'\0' * 16, version=1)[0],
             'version 2': mti.build_image('bav1', 4, 30, version=2)[0], 'BATS3 magic': bats_variants(good)['magic']}
    for name, img in cases.items():
        e, link, err = raw_upload(elf, img)
        if not err or not err.startswith('END') or 'fatal' not in err:
            errs.append('%s: radio answered END with %r' % (name, err))
        else:
            info.append('%s: radio refuses at END' % name)
        if bytes(e.m.nor.mem[0x10000:0x10040]) != b'\xff' * 64:
            errs.append('%s: header area not erased after a rejected upload' % name)
        if eh.nor_window_problems(e.m.nor):
            errs.append('%s: NOR window problems' % name)
        Image.frombytes('RGB', (160, 128), e.m.lcd.rgb_bytes()).save(
            os.path.join(OUT, 'upload_bad_%s.png' % name.replace(' ', '_')))
    # oversize BEGIN -> fatal
    link.reset_input()
    link.write(up.frame(up.CMD_BEGIN, struct.pack('<I', 0x1F0000 - 0x010000 + 1)))
    r = link.read(1, 2.0)
    if r != bytes([up.FATAL]):
        errs.append('oversize BEGIN answered %r' % r)
    else:
        info.append('oversize BEGIN -> 0x18')
    link.reset_input()
    link.write(up.frame(up.CMD_DATA, struct.pack('<I', 0) + b'x' * 64))
    r = link.read(1, 2.0)
    if r != bytes([up.NAK]):
        errs.append('DATA without BEGIN answered %r' % r)
    else:
        info.append('DATA without BEGIN -> NAK')
    if eh.nor_window_problems(e.m.nor):
        errs.append('NOR window problems')
    return errs, info


def t_tools():
    import replace_audio
    import upload as up
    errs, info = [], []
    d = os.path.join(OUT, 'tools')
    os.makedirs(d, exist_ok=True)
    leds = mti.pack_leds(mti.play_leds(4300))
    good, tone, n = mti.build_image('bav1', 4, 30, leds=leds)
    small = mti.stress_tone(4000)
    bats, leds2 = mti.pack3(small), mti.pack_leds([(5, 1, 0), (9, 0, 0)])
    u = mti.unpack3(mti.pack3(tone))
    if (u.word != tone.word).any() or (u.gain != tone.gain).any():
        errs.append('reference packer: unpack3(pack3(x)) != x')
    try:
        import polysynth as ps
        for t in (tone, small):
            x = ps.pack3(ps.Stream3(t.word.astype(np.uint16), t.gain.astype(np.uint8)))
            if x[:6] + x[8:] != bats[:6] + mti.pack3(t)[8:]:       # the lead may set flag bit 0 (offset 6)
                errs.append('tools/polysynth.py pack3() differs from the reference packer')
        info.append('polysynth.pack3() == reference packer (even and odd tick count)')
    except ImportError as ex:
        info.append('tools/polysynth.py not usable (%s): not compared' % ex)
    for name, data in (('a.bats3', bats), ('a.leds', leds2)):
        with open(os.path.join(d, name), 'wb') as f:
            f.write(data)
    # replace_audio.py as a program: v1, v2 and v3 input, with and without --leds
    v1, v2, v3 = (os.path.join(d, 'v%d.img' % k) for k in (1, 2, 3))
    for p, data in ((v1, v1_image()), (v2, mti.build_image('bav1', 4, 30, version=2)[0]), (v3, good)):
        with open(p, 'wb') as f:
            f.write(data)
    for src, with_leds, want_leds in ((v1, True, leds2), (v2, False, b''), (v3, True, leds2), (v3, False, leds)):
        out = os.path.join(d, 'out.img')
        r = subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'replace_audio.py'), '--img', src, '--bats3',
                            os.path.join(d, 'a.bats3'), '--out', out] +
                           (['--leds', os.path.join(d, 'a.leds')] if with_leds else [] if want_leds else ['--no-leds']),
                           capture_output=True, text=True)
        if r.returncode:
            errs.append('replace_audio %s: rc %d: %s' % (src, r.returncode, r.stderr[-200:]))
            continue
        a, b = open(src, 'rb').read(), open(out, 'rb').read()
        pa, pb = encode.parse_image(a), encode.parse_image(b)
        same = [k for k in ('width', 'height', 'fps_num', 'fps_den', 'frame_count', 'video_len') if pa[k] != pb[k]]
        if same or pb['version'] != 3 or not (pb['header_crc_ok'] and pb['payload_crc_ok']):
            errs.append('replace_audio %s: version %d, differs in %s' % (src, pb['version'], same))
        if a[pa['video_off']:pa['video_off'] + pa['video_len']] != b[pb['video_off']:pb['video_off'] + pb['video_len']]:
            errs.append('replace_audio %s: video bytes changed' % src)
        if b[pb['audio_off']:pb['audio_off'] + pb['audio_len']] != bats or len(b) != pb['total_len']:
            errs.append('replace_audio %s: audio section is not the BATS3 file' % src)
        if b[pb['led_off']:pb['led_off'] + pb['led_len']] != want_leds:
            errs.append('replace_audio %s: wrong LED section' % src)
        up.check_image(b)
        info.append('replace_audio: v%d image -> v3, video untouched, CRCs ok, %d LED events' %
                    (pa['version'], pb['led_len'] // 4))
    # missing music or LEDs is an error, and nothing is written
    out = os.path.join(d, 'must_not_exist.img')
    tool = [sys.executable, os.path.join(ROOT, 'tools', 'replace_audio.py'), '--img', v2, '--bats3', os.path.join(d, 'a.bats3')]
    enc = [sys.executable, '-c', 'import sys; sys.path.insert(0, sys.argv.pop(1)); import encode; '
           'encode.DEFAULT_BATS = encode.DEFAULT_LEDS = "nothing_there"; encode.main()', os.path.join(ROOT, 'tools'),
           '--video', 'no.mp4']
    for what, cmd, text in (('replace_audio without LEDs', tool, 'no LED track'),
                            ('encode without music', enc + ['--no-leds'], 'no music'),
                            ('encode without LEDs', enc + ['--silent'], 'no LED track')):
        r = subprocess.run(cmd + ['--out', out], capture_output=True, text=True)
        if r.returncode == 0 or text not in r.stderr or os.path.exists(out):
            errs.append('%s: rc %d, %s' % (what, r.returncode, r.stderr[-200:]))
        else:
            info.append('%s: refused (%s)' % (what, r.stderr.strip()[:60]))
    for what, img in (('v1 firmware', open(v1, 'rb').read()[:-1]), ('not an image', b'x' * 100)):
        try:
            replace_audio.replace_audio(img, bats)
            errs.append('replace_audio accepted a damaged file (%s)' % what)
        except ValueError:
            pass
    # upload.py's own check of the file, through its command line (exit code 2 before any serial port is opened)
    bad = bats_variants(good)
    crc = bytearray(good)
    crc[-1] ^= 1
    cases = [('v3 image', good, 3, ''), ('silent v3 image', encode.build_image(8, 8, 30, 1, 0, b'', b''), 3, ''),
             ('v1 image', open(v1, 'rb').read(), 2, 'older firmware v1.x'),
             ('v2 image', open(v2, 'rb').read(), 2, 'older firmware v2.0'), ('payload CRC', bytes(crc), 2, 'payload CRC')]
    cases += [(k, x, 2, 'bad LED section' if k.startswith('LED') else 'bad audio section') for k, x in bad.items()]
    for what, img, rc_want, text in cases:
        p = os.path.join(d, 'u.img')
        with open(p, 'wb') as f:
            f.write(img)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = up.main(['NO_SUCH_PORT', p])      # 3 = file accepted, port does not exist
        if rc != rc_want or text not in err.getvalue():
            errs.append('upload.py %s: exit %s (expected %d), %s' % (what, rc, rc_want, err.getvalue().strip()))
        else:
            info.append('upload.py: %s %s' % (what, 'accepted' if rc == 3 else 'refused: ' + err.getvalue().strip()
                                              .split('u.img: ')[-1]))
    return errs, info


def run_jobs(names, jobs):
    """Each test in its own process (same options, same output folder), the slow ones first."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    names.sort(key=lambda n: -len(n) if n in ('stress', 'stress_interp', 'real', 'upload_real') else 0)
    skip = {'--only', '--jobs'}
    args = [x for i, x in enumerate(sys.argv[1:], 1) if x not in skip and sys.argv[i - 1] not in skip]
    rep, failed = [], 0
    with ThreadPoolExecutor(jobs) as ex:
        runs = {ex.submit(subprocess.run, [sys.executable, os.path.abspath(__file__)] + args + ['--only', n],
                          capture_output=True, text=True): n for n in names}
        for f in as_completed(runs):
            r = f.result()
            lines = r.stdout.splitlines()[:-1]
            failed += r.returncode != 0
            rep += lines or ['FAIL %s' % runs[f], '    ERROR ' + r.stderr[-400:]]
            print('\n'.join(lines or rep[-2:]), flush=True)
    with open(os.path.join(OUT, 'report.txt'), 'w') as f:
        f.write('\n'.join(rep) + '\n')
    print('%s: %d failed' % ('ALL PASSED' if not failed else 'FAILURES', failed))
    return 1 if failed else 0


def main():
    global GAIN_SCALE, CPI, REAL_IMG
    ap = argparse.ArgumentParser()
    ap.add_argument('--elf', default=os.path.join(ROOT, 'fw', 'build', 'badapple.elf'))
    ap.add_argument('--stub-elf', default=os.path.join(ROOT, 'fw', 'build_stub', 'badapple.elf'))
    ap.add_argument('--only')
    ap.add_argument('--real-seconds', type=float, default=40, help='video seconds emulated by "real" and "stress"')
    ap.add_argument('--gain-scale', type=int, default=128, help='BA_GAIN_SCALE the ELF was built with')
    ap.add_argument('--cpi', type=float, default=1.0, help='emulated CPU cycles per instruction')
    ap.add_argument('--img', default=REAL_IMG, help='image for "real", "stress" (its video) and "upload_real"')
    ap.add_argument('--jobs', type=int, default=1, help='run this many tests side by side')
    ap.add_argument('--out', help='output folder (default test/out); lets several runs work side by side')
    a = ap.parse_args()
    GAIN_SCALE, CPI, REAL_IMG = a.gain_scale, a.cpi, a.img
    if a.out:
        globals()['OUT'] = os.path.abspath(a.out)
    os.makedirs(OUT, exist_ok=True)
    img_ok = mti.build_image('bav1', 4, 30)[0]
    hdr_bad = bytearray(img_ok)
    hdr_bad[9] ^= 0x01
    tests = [
        ('tools', lambda: t_tools()),
        ('play', lambda: t_play(a.elf, 'bav1', 'play')),
        ('play_interp', lambda: t_play(a.elf, 'bav1', 'play_interp', True)),
        ('play_stub', lambda: t_play(a.stub_elf, 'raw', 'play_stub')),
        ('underrun', lambda: t_underrun(a.elf)),
        ('exit_burst', lambda: t_exit_burst(a.elf)),
        ('sparse', lambda: t_sparse(a.elf)),
        ('latency', lambda: t_latency(a.elf)),
        ('menu_boot', lambda: t_menu_boot(a.elf)),
        ('knob', lambda: t_knob(a.elf)),
        ('bad_video', lambda: t_bad_video(a.elf)),
        ('blank', lambda: t_upload_screen(a.elf, 'blank', mti.make_nor(None))),
        ('bad_header', lambda: t_upload_screen(a.elf, 'bad_header', mti.make_nor(bytes(hdr_bad)))),
        ('v1_image', lambda: t_upload_screen(a.elf, 'v1_image', mti.make_nor(v1_image()))),
        ('v2_image', lambda: t_upload_screen(a.elf, 'v2_image', mti.make_nor(mti.build_image('bav1', 4, 30, version=2)[0]))),
        ('bad_bats', lambda: t_bad_bats(a.elf, img_ok)),
        ('upload', lambda: t_upload(a.elf)),
        ('upload_bad', lambda: t_upload_bad(a.elf)),
        ('upload_real', lambda: t_upload_real(a.elf)),
        ('real', lambda: t_real(a.elf, a.real_seconds, 'real')),
        ('stress', lambda: t_real(a.elf, a.real_seconds, 'stress')),
        ('stress_interp', lambda: t_real(a.elf, a.real_seconds, 'stress_interp')),
    ]
    only = set(a.only.split(',')) if a.only else None
    if a.jobs > 1:
        return run_jobs([n for n, _ in tests if not only or n in only], a.jobs)
    failed = 0
    rep = []
    for name, fn in tests:
        if only and name not in only:
            continue
        if name == 'play_stub' and not os.path.exists(a.stub_elf):
            rep.append('SKIP %s (no %s)' % (name, a.stub_elf))
            print(rep[-1])
            continue
        try:
            errs, info = fn()
        except Skip as ex:
            rep.append('SKIP %s (%s)' % (name, ex))
            print(rep[-1])
            continue
        except Fail as ex:
            errs, info = [str(ex)], []
        status = 'PASS' if not errs else 'FAIL'
        failed += bool(errs)
        rep.append('%s %s' % (status, name))
        rep += ['    ' + i for i in info] + ['    ERROR ' + x for x in errs[:20]]
        print('\n'.join(rep[-(1 + len(info) + min(len(errs), 20)):]))
        sys.stdout.flush()
    with open(os.path.join(OUT, 'report.txt'), 'w') as f:
        f.write('\n'.join(rep) + '\n')
    print('%s: %d failed' % ('ALL PASSED' if not failed else 'FAILURES', failed))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
