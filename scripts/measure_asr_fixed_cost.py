"""Measure whether faster-whisper segment cost is fixed or duration-proportional.

Whisper-family encoders process a fixed 30-second mel window regardless of
input length, so short live-caption segments may pay the same inference cost
as long ones. This script transcribes slices of increasing duration and
reports elapsed time per slice; a flat elapsed curve confirms fixed-cost
dominance, which decides whether the G13 latency target can ever be met by
optimization within the frozen model scope.

Usage (repository venv, models already downloaded):

    ./.venv/Scripts/python.exe scripts/measure_asr_fixed_cost.py

Note: fixtures are 22.05 kHz; faster-whisper treats input as 16 kHz, so the
effective audio durations are ~1.38x the nominal slice labels. The shape of
the curve — the thing being measured — is unaffected by this rescaling.
"""

from __future__ import annotations

import sys
import time
import wave
from pathlib import Path

import numpy as np


def read_wav_mono(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as handle:
        rate = handle.getframerate()
        channels = handle.getnchannels()
        frames = handle.readframes(handle.getnframes())
    audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    return audio, rate


def main() -> int:
    repo = Path(__file__).resolve().parents[1]
    model_root = Path.home() / "AppData" / "Local" / "lingualive" / "models" / "faster-whisper-base"
    if not model_root.exists():
        cache_root = Path.home() / ".cache" / "lingualive" / "models" / "faster-whisper-base"
        model_root = cache_root if cache_root.exists() else model_root
    if not model_root.exists():
        print("faster-whisper-base model not found; run scripts/download_models.py first")
        return 1

    from faster_whisper import WhisperModel

    model = WhisperModel(
        str(model_root),
        device="cpu",
        compute_type="int8",
        cpu_threads=4,
        local_files_only=True,
    )

    speech, rate = read_wav_mono(repo / "fixtures" / "generated" / "en-short.wav")
    long_speech, _ = read_wav_mono(repo / "fixtures" / "generated" / "en-dialogue-1min.wav")

    cases: list[tuple[float, np.ndarray]] = [
        (1.0, speech[: int(1.0 * rate)].copy()),
        (2.0, speech[: int(2.0 * rate)].copy()),
        (4.0, speech[: int(4.0 * rate)].copy()),
        (len(speech) / rate, speech),
        (8.0, long_speech[: int(8.0 * rate)].copy()),
        (16.0, long_speech[: int(16.0 * rate)].copy()),
    ]

    warm = speech[: int(1.0 * rate)].copy()
    start = time.perf_counter()
    list(model.transcribe(warm, beam_size=1, vad_filter=False)[0])
    print(f"warmup first pass: {time.perf_counter() - start:.2f}s (includes lazy load)")

    for nominal, audio in cases:
        times = []
        for _ in range(3):
            start = time.perf_counter()
            segments, _info = model.transcribe(audio, beam_size=1, vad_filter=False)
            list(segments)
            times.append(time.perf_counter() - start)
        median = sorted(times)[1]
        print(
            f"audio {nominal:5.2f}s -> elapsed median {median:.2f}s  "
            f"reps={[round(x, 2) for x in times]}  implied_rtf={median / nominal:.2f}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
