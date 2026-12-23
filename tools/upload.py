#!/usr/bin/env python3
"""Upload a Bad Apple video image (badapple.img) to the radio over the K1 programming cable.

    python upload.py COM5 badapple.img [--retries N]
    python upload.py COM5 --probe            (only checks that the radio answers)

On the radio: hold MENU while switching it on (or start it with no video stored): the screen says
"WAITING FOR VIDEO". 115200 8N1. ~1.9 MB takes about 3 minutes.

Protocol (docs/SPEC.md "Upload protocol"): frames 0xA5 0x5A | cmd | len u16 LE | payload | CRC-16/CCITT-FALSE LE over
cmd..payload; the radio answers one byte 0x06 ACK / 0x15 NAK (resend) / 0x18 fatal. HELLO=1 (reply ACK +
"BAPL1 <max>\\n"), BEGIN=2 (u32 total), DATA=3 (u32 offset + <= 4096 bytes, sequential), END=4 (radio verifies the
whole image, then ACK). Exit codes: 0 ok, 1 radio/protocol error, 2 bad arguments or image, 3 serial port error,
130 interrupted.
"""
import argparse
import struct
import sys
import time
import zlib

ACK, NAK, FATAL = 0x06, 0x15, 0x18
CMD_HELLO, CMD_BEGIN, CMD_DATA, CMD_END = 1, 2, 3, 4
CHUNK = 4096
MAGIC = 0x4C504142
BATS_MAGIC = 0x33544142     # audio section "BAT3" (SPEC)
VID_MAX = 0x1F0000 - 0x010000

T_HELLO = 1.0      # s
T_BEGIN = 2.0
T_DATA = 8.0       # erase 64 KB (typ. 0.15 s, max ~2 s) + 4 KB program + verify, with margin
T_END = 30.0       # radio re-reads and CRCs the whole image (~2 s for 1.9 MB)
RESYNC_S = 0.6     # radio drops a partial frame after a 0.3 s gap


class UploadError(Exception):
    pass


def crc16(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def frame(cmd, payload=b''):
    body = bytes([cmd]) + struct.pack('<H', len(payload)) + payload
    return b'\xA5\x5A' + body + struct.pack('<H', crc16(body))


def check_image(img):
    """Same checks as the radio's header parser; raises UploadError with a readable reason."""
    if len(img) < 64:
        raise UploadError('image too small (%d bytes)' % len(img))
    (magic, ver, hsz, w, h, fn, fd, nfr, voff, vlen, aoff, alen, total, pcrc) = struct.unpack_from('<IHHHHHHIIIIIII', img)
    if magic != MAGIC:
        raise UploadError('not a Bad Apple image (magic %08X, expected "BAPL")' % magic)
    if ver in (1, 2):
        raise UploadError('this file is for the older firmware v%s; use the new v2.1 video file' % {1: '1.x', 2: '2.0'}[ver])
    if ver != 3 or hsz != 64:
        raise UploadError('unsupported image version %d / header size %d' % (ver, hsz))
    if zlib.crc32(img[:60]) & 0xFFFFFFFF != struct.unpack_from('<I', img, 60)[0]:
        raise UploadError('header CRC mismatch (corrupt file)')
    if total != len(img):
        raise UploadError('header total_len %d != file size %d' % (total, len(img)))
    if total > VID_MAX:
        raise UploadError('image is %d bytes, the radio holds at most %d' % (total, VID_MAX))
    if zlib.crc32(img[64:]) & 0xFFFFFFFF != pcrc:
        raise UploadError('payload CRC mismatch (corrupt file)')
    if not (0 < w <= 160 and w % 8 == 0 and 0 < h <= 128 and fn and fd):
        raise UploadError('bad video geometry %dx%d @ %d/%d fps' % (w, h, fn, fd))
    if aoff < 64 or alen < 16 or aoff + alen > total:
        raise UploadError('bad audio section (offset %d, %d bytes)' % (aoff, alen))
    amagic, tick_hz, flags, ticks, slen = struct.unpack_from('<IHHII', img, aoff)
    if amagic != BATS_MAGIC or tick_hz != 2000 or flags > 1 or slen != (ticks + 1) // 2 * 5 or 16 + slen > alen:
        raise UploadError('bad audio section header (magic %08X, %d ticks/s, %d ticks, stream %d of %d bytes)'
                          % (amagic, tick_hz, ticks, slen, alen))
    loff, llen = struct.unpack_from('<II', img, 44)
    if llen and (loff < 64 or llen % 4 or loff + llen > total):
        raise UploadError('bad LED section (offset %d, %d bytes)' % (loff, llen))
    return {'w': w, 'h': h, 'fps': fn / fd, 'frames': nfr, 'total': total}


class SerialLink:
    def __init__(self, port, baud=115200):
        import serial
        try:
            self.s = serial.Serial(port, baud, bytesize=8, parity='N', stopbits=1, timeout=0.05,
                                   write_timeout=5)
        except serial.SerialException as e:
            raise OSError('cannot open %s: %s' % (port, e))

    def write(self, data):
        self.s.write(data)
        self.s.flush()

    def read(self, n, timeout):
        end = time.monotonic() + timeout
        out = b''
        while len(out) < n and time.monotonic() < end:
            out += self.s.read(n - len(out))
        return out

    def reset_input(self):
        self.s.reset_input_buffer()

    def sleep(self, s):
        time.sleep(s)

    def close(self):
        self.s.close()


def transact(link, cmd, payload, timeout, retries, what):
    """Send one frame until ACK. NAK / no answer -> resend (after a resync pause). FATAL -> UploadError."""
    data = frame(cmd, payload)
    last = 'no answer'
    for attempt in range(retries + 1):
        link.reset_input()
        link.write(data)
        r = link.read(1, timeout)
        if r == bytes([ACK]):
            return attempt
        if r == bytes([FATAL]):
            raise UploadError('%s: radio reported a fatal error (see the radio screen)' % what)
        last = 'NAK (radio saw a damaged frame)' if r == bytes([NAK]) else (
            'no answer within %.0f s' % timeout if not r else 'unexpected reply 0x%02X' % r[0])
        link.sleep(RESYNC_S)
    raise UploadError('%s failed after %d attempts: %s' % (what, retries + 1, last))


def hello(link, retries):
    for attempt in range(retries + 1):
        link.reset_input()
        link.write(frame(CMD_HELLO))
        r = link.read(1, T_HELLO)
        if r == bytes([ACK]):
            line = b''
            while not line.endswith(b'\n'):
                c = link.read(1, T_HELLO)
                if not c:
                    break
                line += c
            txt = line.decode('ascii', 'replace').strip()
            if not txt.startswith('BAPL1 '):
                raise UploadError('unexpected HELLO reply %r (is this the Bad Apple firmware?)' % txt)
            return int(txt.split()[1])
        link.sleep(RESYNC_S)
    raise UploadError('the radio does not answer. Is it switched on in upload mode ("WAITING FOR VIDEO": hold '
                      'MENU while switching on), is the K1 cable plugged in firmly, is this the right COM port?')


def fmt_t(s):
    s = int(s + 0.5)
    return '%d:%02d' % (s // 60, s % 60)


def upload(link, img, retries=5, out=sys.stdout, clock=time.monotonic):
    info = check_image(img)
    maxb = hello(link, retries)
    out.write('Radio ready (max %d bytes). Image: %d bytes, %dx%d, %.2f fps, %d frames\n'
              % (maxb, info['total'], info['w'], info['h'], info['fps'], info['frames']))
    if len(img) > maxb:
        raise UploadError('image (%d bytes) larger than the radio accepts (%d)' % (len(img), maxb))
    transact(link, CMD_BEGIN, struct.pack('<I', len(img)), T_BEGIN, retries, 'BEGIN')
    t0 = clock()
    resends = 0
    for off in range(0, len(img), CHUNK):
        resends += transact(link, CMD_DATA, struct.pack('<I', off) + img[off:off + CHUNK], T_DATA, retries,
                            'DATA at offset %d' % off)
        done = min(off + CHUNK, len(img))
        el = clock() - t0
        rate = done / el if el > 0 else 0
        eta = (len(img) - done) / rate if rate > 0 else 0
        out.write('\r  %7d / %d bytes  %5.1f%%  %5.1f KB/s  ETA %s   ' %
                  (done, len(img), 100.0 * done / len(img), rate / 1024, fmt_t(eta)))
        out.flush()
    out.write('\nVerifying on the radio...\n')
    transact(link, CMD_END, b'', T_END, retries, 'END (image verification)')
    out.write('Upload complete in %s (%d resent frames). The radio now plays the video.\n'
              % (fmt_t(clock() - t0), resends))
    return resends


def main(argv=None):
    ap = argparse.ArgumentParser(description='Upload a Bad Apple image to the radio (K1 cable).')
    ap.add_argument('port', help='serial port, e.g. COM5')
    ap.add_argument('image', nargs='?', help='badapple.img')
    ap.add_argument('--retries', type=int, default=5, help='resends per frame before giving up (default 5)')
    ap.add_argument('--probe', action='store_true', help='only send HELLO and print the answer')
    ap.add_argument('--baud', type=int, default=115200)
    a = ap.parse_args(argv)
    if not a.probe and not a.image:
        ap.error('image file required (or --probe)')
    img = None
    if not a.probe:
        try:
            with open(a.image, 'rb') as f:
                img = f.read()
            check_image(img)
        except OSError as e:
            print('error: cannot read %s: %s' % (a.image, e), file=sys.stderr)
            return 2
        except UploadError as e:
            print('error: %s: %s' % (a.image, e), file=sys.stderr)
            return 2
    try:
        link = SerialLink(a.port, a.baud)
    except ImportError:
        print('error: pyserial is not installed (pip install pyserial)', file=sys.stderr)
        return 3
    except OSError as e:
        print('error: %s' % e, file=sys.stderr)
        return 3
    try:
        if a.probe:
            maxb = hello(link, a.retries)
            print('Radio answered: Bad Apple player in upload mode, accepts up to %d bytes.' % maxb)
            return 0
        upload(link, img, a.retries)
        return 0
    except UploadError as e:
        print('\nerror: %s' % e, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print('\ninterrupted. Re-run the upload; the radio stays in upload mode until a full image is verified.',
              file=sys.stderr)
        return 130
    except OSError as e:
        print('\nerror: serial port: %s' % e, file=sys.stderr)
        return 3
    finally:
        link.close()


if __name__ == '__main__':
    sys.exit(main())
