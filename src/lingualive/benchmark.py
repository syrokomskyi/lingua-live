"""Local calibration and measurement harness.

The harness never sends text to Azure. It measures local ASR only; live
end-to-end network latency is reported separately when an authorized real key is
explicitly used by the operator.
"""

from __future__ import annotations

import json
import statistics
import time
import wave
from pathlib import Path

import numpy as np
import psutil
import soxr

from .audio import float32_to_pcm16le, pcm16le_bytes_to_float32
from .models import load_manifest, require_verified_artifact
from .recognition import FasterWhisperRecognizer


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((q / 100.0) * (len(ordered) - 1))))
    return ordered[index]


def read_wav_16k(path: Path) -> tuple[bytes, float]:
    with wave.open(str(path), "rb") as wav:
        if wav.getsampwidth() != 2:
            raise ValueError(f"{path}: PCM16 WAV required")
        rate = wav.getframerate()
        channels = wav.getnchannels()
        raw = wav.readframes(wav.getnframes())
    samples = pcm16le_bytes_to_float32(raw)
    if channels > 1:
        usable = samples.size - samples.size % channels
        samples = samples[:usable].reshape(-1, channels).mean(axis=1, dtype=np.float32)
    if rate != 16000:
        samples = soxr.resample(samples, rate, 16000, quality="VHQ")
    duration = len(samples) / 16000.0
    return float32_to_pcm16le(samples), duration


def benchmark_fixture_dir(
    *,
    fixture_dir: Path,
    model_root: Path,
    manifest_path: Path,
    profiles: list[str],
    cpu_threads: int,
    output: Path | None = None,
) -> dict:
    fixtures = sorted(fixture_dir.glob("*.wav"))
    if not fixtures:
        raise FileNotFoundError(f"no .wav fixtures in {fixture_dir}")
    manifest = load_manifest(manifest_path)
    process = psutil.Process()
    result = {
        "schema": "lingualive/benchmark@1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "fixture_dir": str(fixture_dir),
        "fixtures": [item.name for item in fixtures],
        "profiles": {},
        "limitations": [
            "local synthetic/self-generated fixtures are not proof of real film dialogue quality",
            "ASR-only benchmark excludes Azure network latency by design",
        ],
    }
    for profile in profiles:
        artifact = manifest[f"faster-whisper-{profile}"]
        model_dir = require_verified_artifact(artifact, model_root)
        recognizer = FasterWhisperRecognizer(
            model_dir=model_dir,
            profile=profile,
            cpu_threads=cpu_threads,
            revision=artifact.revision,
        )
        rows = []
        warmup_rows = []
        rss_start = process.memory_info().rss
        for fixture_index, fixture in enumerate(fixtures):
            pcm, duration = read_wav_16k(fixture)
            if fixture_index == 0:
                warmup_started = time.perf_counter()
                recognizer.recognize(pcm, source_mode="auto")
                warmup_rows.append(
                    {
                        "fixture": fixture.name,
                        "elapsed_seconds": time.perf_counter() - warmup_started,
                    }
                )
            started = time.perf_counter()
            recognition = recognizer.recognize(pcm, source_mode="auto")
            elapsed = time.perf_counter() - started
            rows.append(
                {
                    "fixture": fixture.name,
                    "audio_seconds": duration,
                    "elapsed_seconds": elapsed,
                    "rtf": elapsed / duration if duration else None,
                    "language": recognition.source_lang,
                    "language_probability": recognition.language_probability,
                    "status": recognition.status,
                    "text_chars": len(recognition.text),
                }
            )
        elapsed_values = [row["elapsed_seconds"] for row in rows]
        rtf_values = [row["rtf"] for row in rows if row["rtf"] is not None]
        result["profiles"][profile] = {
            "revision": artifact.revision,
            "cpu_threads": cpu_threads,
            "runs": rows,
            "warmup_runs": warmup_rows,
            "p50_seconds": percentile(elapsed_values, 50),
            "p95_seconds": percentile(elapsed_values, 95),
            "mean_rtf": statistics.mean(rtf_values) if rtf_values else None,
            "max_rtf": max(rtf_values) if rtf_values else None,
            "rss_delta_bytes": process.memory_info().rss - rss_start,
        }
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result
