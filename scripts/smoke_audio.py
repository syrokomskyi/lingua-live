#!/usr/bin/env python3
"""Manual Windows render-loopback smoke test.

Plays the self-generated tone fixture through the default render endpoint and
verifies that WASAPI loopback receives non-silent frames. Optionally uses an
installed Chromium/Chrome executable; without --chrome it uses System.Media.
"""

from __future__ import annotations

import argparse
import itertools
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import contextlib

from lingualive.audio import WasapiLoopbackSource


def start_player(root: Path, chrome: Path | None):
    tone = root / "fixtures" / "generated" / "tone-440.wav"
    if chrome is None:
        command = f"(New-Object System.Media.SoundPlayer '{tone}').PlaySync()"
        return subprocess.Popen(["powershell", "-NoProfile", "-Command", command])
    html = (root / "fixtures" / "generated" / "audio-test.html").as_uri()
    profile = tempfile.mkdtemp(prefix="lingualive-audio-smoke-")
    return subprocess.Popen(
        [
            str(chrome),
            f"--user-data-dir={profile}",
            "--autoplay-policy=no-user-gesture-required",
            "--new-window",
            html,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--chrome", type=Path, default=None)
    parser.add_argument("--frames", type=int, default=25)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    player = start_player(root, args.chrome)
    time.sleep(0.8 if args.chrome else 0.2)
    source = WasapiLoopbackSource(chunk_ms=64)
    peaks: list[float] = []
    try:
        for frame in itertools.islice(source.frames(), args.frames):
            peaks.append(float(np.max(np.abs(frame.samples))) if len(frame.samples) else 0.0)
    finally:
        source.close()
        with contextlib.suppress(Exception):
            player.terminate()
        if args.chrome:
            subprocess.run(
                ["taskkill", "/PID", str(player.pid), "/T", "/F"], capture_output=True, timeout=5
            )
    result = {
        "frames": len(peaks),
        "max_peak": max(peaks) if peaks else 0.0,
        "nonzero_frames": sum(peak > 0.01 for peak in peaks),
        "player": "chromium" if args.chrome else "system-media",
    }
    print(result)
    return 0 if len(peaks) == args.frames and result["nonzero_frames"] >= args.frames // 2 else 1


if __name__ == "__main__":
    raise SystemExit(main())
