#!/usr/bin/env python3
"""Makes the radio's video file from your own copies of the video and the MIDI file, in one go.

    python tools/make_image.py --video VIDEO --midi MIDI [--out badapple.img] [--plain] [--preview preview.mp4]

Runs arrange.py (music), leds.py (light show) and encode.py (picture + everything into one file), see docs/VIDEO-FILE.md.
The steps leave build/music.bats3 and build/leds.bin; the scripts can also be run one by one.
"""
import argparse
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(os.path.dirname(HERE), "build")


def run(script, *args):
    print(f"== {script}", flush=True)
    r = subprocess.run([sys.executable, os.path.join(HERE, script), *args])
    if r.returncode:
        sys.exit(f"{script} failed")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--video", required=True)
    ap.add_argument("--midi", required=True)
    ap.add_argument("--out", default="badapple.img")
    ap.add_argument("--plain", action="store_true", help='without the "interpolate the gain at 4 kHz" option')
    ap.add_argument("--preview", help="also write what the screen will show (.mp4 or .gif)")
    ap.add_argument("--build", default=BUILD, help="folder for the intermediate files (default: build)")
    a = ap.parse_args()
    os.makedirs(a.build, exist_ok=True)
    music, leds = os.path.join(a.build, "music.bats3"), os.path.join(a.build, "leds.bin")
    src = ("--video", a.video, "--midi", a.midi)
    run("arrange.py", *src, "--out", music, *(["--plain"] if a.plain else []))
    run("leds.py", *src, "--out", leds)
    run("encode.py", "--video", a.video, "--bats3", music, "--leds", leds, "--out", a.out,
        *(["--preview", a.preview] if a.preview else []))


if __name__ == "__main__":
    main()
