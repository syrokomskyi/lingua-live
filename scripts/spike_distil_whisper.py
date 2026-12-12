"""G13 decision spike: measure distil-large-v3 versus the frozen base model.

Decision-support measurement only — does not touch the product. Answers the
two questions docs/g13-scope-decision-draft.md says must be resolved before
any spec amendment:

1. Latency: is the fixed per-segment cost of distil-large-v3 (int8, CPU,
   4 threads) anywhere near the ~1.0 s budget the p50 <= 2 s target implies?
   Measured with the same fixed-cost methodology as measure_asr_fixed_cost.py.
2. Quality: does multilingual output for de/en/ru stay sane compared to the
   frozen base model on the self-owned TTS fixtures?

Usage (repository venv; downloads the model into the HF cache on first run):

    ./.venv/Scripts/python.exe scripts/spike_distil_whisper.py

Note the fixture sample-rate caveat from measure_asr_fixed_cost.py applies
here identically; both models see the same audio, so comparisons are fair.
"""

from __future__ import annotations

import json
import sys
import time
import wave
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
FIXTURES = REPO / "fixtures" / "generated"
OUT = REPO / "benchmarks" / "spike-whisper-family-latency.json"


def read_wav_mono(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as handle:
        rate = handle.getframerate()
        channels = handle.getnchannels()
        frames = handle.readframes(handle.getnframes())
    audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    return audio, rate


def transcribe(model, audio: np.ndarray, language: str | None = None) -> tuple[str, float]:
    started = time.monotonic()
    segments, _info = model.transcribe(audio, language=language, beam_size=1, vad_filter=False)
    text = " ".join(segment.text.strip() for segment in segments)
    return text, time.monotonic() - started


def main() -> int:
    # Windows consoles default to cp1252 and crash printing Cyrillic
    # transcriptions; the report itself is written as UTF-8 regardless.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from faster_whisper import WhisperModel

    base_root = Path.home() / "AppData" / "Local" / "lingualive" / "models" / "faster-whisper-base"
    if not base_root.exists():
        print("base model artifact missing; run scripts/download_models.py first")
        return 1

    print("loading base (frozen production artifact)...")
    base = WhisperModel(str(base_root), device="cpu", compute_type="int8", cpu_threads=4)
    print("loading distil-large-v3 (downloads into HF cache on first run)...")
    distil = WhisperModel("distil-large-v3", device="cpu", compute_type="int8", cpu_threads=4)
    print("loading tiny (whisper-family lower bound candidate)...")
    tiny = WhisperModel("tiny", device="cpu", compute_type="int8", cpu_threads=4)

    report: dict = {
        "schema": "lingualive/distil-spike@1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "config": {"compute_type": "int8", "cpu_threads": 4, "beam_size": 1},
        "machine_note": "idle machine, no soak or other load running",
    }

    # 1. fixed-cost curve on the en dialogue (same methodology as the base analysis)
    audio, rate = read_wav_mono(FIXTURES / "en-dialogue-1min.wav")
    curves = {}
    for label, model in (("base", base), ("distil-large-v3", distil), ("tiny", tiny)):
        curve = []
        for seconds in (1, 2, 4, 8, 16):
            slice_audio = audio[: int(seconds * rate)]
            _text, elapsed = transcribe(model, slice_audio, language="en")
            curve.append({"slice_seconds_nominal": seconds, "elapsed_seconds": round(elapsed, 3)})
            print(f"  {label} fixed-cost {seconds}s -> {elapsed:.2f}s")
        curves[label] = curve
    report["fixed_cost_curves_en"] = curves

    # 2. per-language RTF and quality side-by-side on the short fixtures
    languages = {}
    for lang in ("de", "en", "ru"):
        fixture = FIXTURES / f"{lang}-short.wav"
        lang_audio, lang_rate = read_wav_mono(fixture)
        duration = len(lang_audio) / lang_rate
        entry: dict = {"fixture_seconds": round(duration, 2)}
        for label, model in (("base", base), ("distil-large-v3", distil), ("tiny", tiny)):
            text, elapsed = transcribe(model, lang_audio, language=lang)
            entry[label] = {
                "elapsed_seconds": round(elapsed, 3),
                "rtf": round(elapsed / duration, 3),
                "text": text,
            }
            print(f"  {lang} {label}: rtf {elapsed / duration:.2f}, text: {text[:70]!r}")
        languages[lang] = entry
    report["per_language"] = languages

    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"report written to {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
