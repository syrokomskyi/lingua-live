from __future__ import annotations

import os
import wave
from pathlib import Path

import numpy as np
import pytest
import soxr

from lingualive.audio import float32_to_pcm16le, pcm16le_bytes_to_float32
from lingualive.models import load_manifest, require_verified_artifact
from lingualive.recognition import FasterWhisperRecognizer
from lingualive.vad import SileroOnnxVad


def model_root() -> Path:
    return (
        Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local")))
        / "LinguaLive"
        / "models"
    )


def repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def require_local_models():
    root = model_root()
    manifest_path = repo_root() / "models.lock.json"
    if not manifest_path.exists() or not root.exists():
        pytest.skip("verified local model artifacts are not installed on this machine")
    manifest = load_manifest(manifest_path)
    try:
        vad_dir = require_verified_artifact(manifest["silero-vad"], root)
        base_dir = require_verified_artifact(manifest["faster-whisper-base"], root)
    except FileNotFoundError as exc:
        pytest.skip(f"model artifact incomplete: {exc}")
    return manifest, vad_dir, base_dir


def wav_16k(path: Path):
    with wave.open(str(path), "rb") as wav:
        raw = wav.readframes(wav.getnframes())
        rate = wav.getframerate()
    samples = pcm16le_bytes_to_float32(raw)
    if rate != 16000:
        samples = soxr.resample(samples, rate, 16000, quality="VHQ")
    return samples.astype(np.float32)


@pytest.mark.slow
def test_real_silero_detects_generated_speech_fixture():
    _, vad_dir, _ = require_local_models()
    samples = wav_16k(repo_root() / "fixtures/generated/en-short.wav")
    vad = SileroOnnxVad(vad_dir / "silero_vad.onnx")
    probs = [vad.probability(samples[i : i + 512]) for i in range(0, len(samples) - 512, 512)]
    assert max(probs) > 0.8
    assert sum(prob >= 0.5 for prob in probs) > 20
    vad.reset()
    assert vad.probability(np.zeros(512, dtype=np.float32)) < 0.1


@pytest.mark.slow
def test_real_faster_whisper_base_transcribes_generated_fixture():
    manifest, _, base_dir = require_local_models()
    samples = wav_16k(repo_root() / "fixtures/generated/en-short.wav")
    recognizer = FasterWhisperRecognizer(
        model_dir=base_dir,
        profile="base",
        cpu_threads=4,
        revision=manifest["faster-whisper-base"].revision,
    )
    result = recognizer.recognize(float32_to_pcm16le(samples), source_mode="en")
    assert result.status == "ok"
    assert result.source_lang == "en"
    assert result.language_probability > 0.75
    assert "we will find a way" in result.text.lower()
