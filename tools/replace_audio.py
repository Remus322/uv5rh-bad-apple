#!/usr/bin/env python3
"""Swap the music and the LED track of an existing Bad Apple image without re-encoding the video.

    python tools/replace_audio.py --img badapple.img --bats3 music.bats3 --leds music.leds --out badapple_v21.img

--img may be an image of any version (1, 2 or 3). The video bytes are copied unchanged; the audio section becomes the
BATS3 stream, the LED section the events of --leds (without --leds: the LED track of --img; if it has none that is an
error unless --no-leds asks for an image without LEDs), the version 3, and both CRCs are recomputed (docs/SPEC.md "NOR image layout"). Exit code 0 = ok.
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import encode  # noqa: E402


def replace_audio(img, bats, leds=None):
    """img: image bytes (any version), bats: BATS3 blob, leds: LED events, None = keep those of img. Returns the new
    image bytes; ValueError if img is not usable."""
    if len(img) < encode.HDR:
        raise ValueError("not a Bad Apple image (too small)")
    d = encode.parse_image(img)
    if not d["magic_ok"] or d["version"] not in (1, 2, 3) or d["hdr_size"] != encode.HDR:
        raise ValueError("not a Bad Apple image")
    if not d["header_crc_ok"] or d["total_len"] > len(img) or not d["payload_crc_ok"]:
        raise ValueError("damaged image (CRC mismatch)")
    voff, vlen = d["video_off"], d["video_len"]
    if voff < encode.HDR or voff + vlen > d["total_len"]:
        raise ValueError("damaged image (video section)")
    if leds is None:
        leds = img[d["led_off"]:d["led_off"] + d["led_len"]] if d["version"] == 3 else b""
    out = encode.build_image(d["width"], d["height"], d["fps_num"], d["fps_den"], d["frame_count"],
                             img[voff:voff + vlen], bats, leds)
    if len(out) > encode.WINDOW:
        raise ValueError(f"result does not fit the radio's memory ({len(out):,} > {encode.WINDOW:,} B)")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--img", required=True, help="existing image (any version)")
    ap.add_argument("--bats3", required=True, help="BATS3 stream (polysynth.pack3)")
    ap.add_argument("--leds", help="LED events, 4 bytes each")
    ap.add_argument("--no-leds", action="store_true", help="build an image without an LED track on purpose")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    with open(a.img, "rb") as f:
        img = f.read()
    bats = encode.load_bats(a.bats3)
    leds = b"" if a.no_leds else encode.load_leds(a.leds) if a.leds else None
    try:
        out = replace_audio(img, bats, leds)
    except ValueError as e:
        sys.exit(f"{a.img}: {e}")
    d = encode.parse_image(out)
    if not d["led_len"] and not a.no_leds:
        sys.exit(f"no LED track: give --leds FILE ({a.img} has none), or --no-leds for an image without one")
    with open(a.out, "wb") as f:
        f.write(out)
    print(f"{a.out}: {len(out):,} B ({100 * len(out) / encode.WINDOW:.1f} % of the radio's memory), "
          f"{d['width']}x{d['height']}, {d['frame_count']} frames, video {d['video_len']:,} B, "
          f"audio {d['audio_len']:,} B, LEDs {d['led_len'] // 4} events" + ("" if a.leds or a.no_leds else f" (kept from {a.img})"))


if __name__ == "__main__":
    main()
