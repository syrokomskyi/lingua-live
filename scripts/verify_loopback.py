"""End-to-end hardware verification of the WASAPI loopback capture path.

Plays the annotated English fixture through the default render endpoint in a
loop, captures it with the production WasapiLoopbackSource, and transcribes
the capture with the production base model. Proves the chain that unit tests
cannot reach: device enumeration, real 48 kHz stereo loopback capture, mono
mixing, resampling to 16 kHz, and ASR on physically captured audio.

WARNING: this plays audible speech through the machine's speakers/headphones
for several seconds. Run it when that is acceptable.

    ./.venv/Scripts/python.exe scripts/verify_loopback.py

Exit code 0 means real audio was captured and recognized; the transcription
is printed for comparison with the fixture's first phrases. Operational fact
established during the original probe: WASAPI loopback reads block while no
application holds the render endpoint active, so playback starts before
capture; the pipeline handles the equivalent real-world case because
pause_capture() closes the source, which unblocks the read.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from lingualive.audio import WasapiLoopbackSource  # noqa: E402


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    fixture = REPO / "fixtures" / "generated" / "en-dialogue-1min.wav"
    if not fixture.exists():
        print(f"fixture missing: {fixture}")
        return 1

    devices = WasapiLoopbackSource.list_loopback_devices()
    print(f"loopback devices: {len(devices)}")
    for device in devices:
        print(
            f"  [{device.get('index')}] {device.get('name')} "
            f"rate={device.get('defaultSampleRate')} ch={device.get('maxInputChannels')}"
        )
    if not devices:
        print("no WASAPI loopback render endpoint found")
        return 1

    playback = subprocess.Popen(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            f"$p = New-Object Media.SoundPlayer '{fixture}'; while ($true) {{ $p.PlaySync() }}",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(2.0)
    print("playback running in a loop; capturing ~6 s...")

    source = WasapiLoopbackSource()
    frames = []
    errors: list[str] = []
    started = time.monotonic()
    try:
        for frame in source.frames():
            frames.append(frame)
            if time.monotonic() - started > 6.0:
                break
    except Exception as exc:  # surface real device errors, they are the point
        errors.append(f"{type(exc).__name__}: {exc}")
    finally:
        source.close()
        playback.kill()

    print(f"frames: {len(frames)}, errors: {errors or 'none'}")
    if not frames or errors:
        return 1

    samples = np.concatenate([frame.samples for frame in frames])
    rate = frames[0].sample_rate
    bin_len = int(rate * 0.5)
    profile = [
        float(np.sqrt(np.mean(np.square(samples[i : i + bin_len]))))
        for i in range(0, len(samples) - bin_len + 1, bin_len)
    ]
    print("RMS per 500ms:", " ".join(f"{value:.4f}" for value in profile))
    peak = max(profile) if profile else 0.0
    if peak <= 0.005:
        print(f"SILENCE ONLY (peak RMS {peak:.4f}) — playback did not reach the loopback")
        return 1
    print(f"peak RMS {peak:.4f} — real audio captured")

    import soxr
    from faster_whisper import WhisperModel

    resampled = soxr.resample(samples, rate, 16_000, quality="VHQ")
    base_root = Path.home() / "AppData" / "Local" / "lingualive" / "models" / "faster-whisper-base"
    model = WhisperModel(str(base_root), device="cpu", compute_type="int8", cpu_threads=4)
    segments, _info = model.transcribe(resampled, language="en", beam_size=1, vad_filter=False)
    text = " ".join(segment.text.strip() for segment in segments)
    print(f"transcription: {text!r}")
    print('reference: phrases from the en dialogue fixture, e.g. "We will find a way."')
    # The capture window starts at an arbitrary point of the playback loop, so
    # any fixture phrase — not necessarily the first — is a positive match.
    fixture_fragments = (
        "find a way",
        "open the door",
        "passengers",
        "train leaves",
        "truth about the signal",
        "until i return",
        "dangerous but necessary",
        "understand your warning",
        "before dawn",
        "not what i meant",
    )
    if any(fragment in text.lower() for fragment in fixture_fragments):
        print("HARDWARE PATH VERIFIED")
        return 0
    print("audio captured but transcription matches no fixture phrase — investigate")
    return 1


if __name__ == "__main__":
    sys.exit(main())
