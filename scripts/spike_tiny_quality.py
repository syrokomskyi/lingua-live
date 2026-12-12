"""G13 decision spike, part 2: tiny-vs-base recognition quality screening.

Answers whether whisper-tiny could ever satisfy the spec's quality review
(WER/CER plus hallucinations on silence, per the G13 metrics text), using
the self-owned annotated TTS fixtures. Decision-support measurement only —
the human G04/G16 reviews remain required regardless of the outcome here.

Method:
- WER/CER of full-file transcription against the known cyclic ground truth
  on the 1-minute de/en/ru dialogues, clean and with added white noise at
  20 dB and 10 dB SNR.
- Hallucination probes: pure silence and speech-free white noise must
  transcribe to nothing; fabricated words are counted.

Screening limitations, stated honestly: TTS speech is cleaner than real
speech, white noise is not room noise, and one minute per language is a
small sample. A tiny failure here is decisive; a tiny pass is not proof.

    ./.venv/Scripts/python.exe scripts/spike_tiny_quality.py
"""

from __future__ import annotations

import json
import re
import sys
import time
import wave
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
from generate_tts_fixture import VOICES  # noqa: E402

FIXTURES = REPO / "fixtures" / "generated"
OUT = REPO / "benchmarks" / "spike-tiny-quality.json"


def read_wav_mono(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as handle:
        rate = handle.getframerate()
        channels = handle.getnchannels()
        frames = handle.readframes(handle.getnframes())
    audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    return audio, rate


def normalize(text: str) -> list[str]:
    lowered = text.lower()
    tokens = re.findall(r"[^\W_]+", lowered, flags=re.UNICODE)
    return tokens


def edit_distance(ref: list, hyp: list) -> int:
    if len(ref) < len(hyp):
        return edit_distance(hyp, ref)
    previous = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        current = [i]
        for j, h in enumerate(hyp, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (r != h)))
        previous = current
    return previous[-1]


def wer_cer(reference: str, hypothesis: str) -> dict:
    ref_words = normalize(reference)
    hyp_words = normalize(hypothesis)
    word_errors = edit_distance(ref_words, hyp_words)
    ref_chars = list(" ".join(ref_words))
    hyp_chars = list(" ".join(hyp_words))
    char_errors = edit_distance(ref_chars, hyp_chars) if ref_chars else 0
    return {
        "wer": round(word_errors / max(1, len(ref_words)), 4),
        "cer": round(char_errors / max(1, len(ref_chars)), 4),
        "ref_words": len(ref_words),
        "hyp_words": len(hyp_words),
    }


def add_noise(audio: np.ndarray, snr_db: float, seed: int = 42) -> np.ndarray:
    rng = np.random.default_rng(seed)
    noise = rng.standard_normal(len(audio)).astype(np.float32)
    signal_power = float(np.mean(np.square(audio)))
    noise_power = float(np.mean(np.square(noise)))
    scale = np.sqrt(signal_power / (noise_power * 10 ** (snr_db / 10)))
    mixed = audio + noise * scale
    peak = float(np.max(np.abs(mixed)))
    if peak > 1.0:
        mixed = mixed / peak
    return mixed.astype(np.float32)


def transcribe(model, audio: np.ndarray, language: str) -> str:
    segments, _info = model.transcribe(audio, language=language, beam_size=1, vad_filter=False)
    return " ".join(segment.text.strip() for segment in segments)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from faster_whisper import WhisperModel

    base_root = Path.home() / "AppData" / "Local" / "lingualive" / "models" / "faster-whisper-base"
    print("loading base and tiny...")
    models = {
        "base": WhisperModel(str(base_root), device="cpu", compute_type="int8", cpu_threads=4),
        "tiny": WhisperModel("tiny", device="cpu", compute_type="int8", cpu_threads=4),
    }

    report: dict = {
        "schema": "lingualive/tiny-quality-spike@1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "method_note": "WER/CER against cyclic TTS ground truth; white noise added at fixed SNR; screening only",
        "quality": {},
        "hallucination": {},
    }

    for lang in ("de", "en", "ru"):
        fixture = FIXTURES / f"{lang}-dialogue-1min.wav"
        annotations = json.loads(
            (FIXTURES / f"{lang}-dialogue-1min.annotations.json").read_text(encoding="utf-8")
        )
        phrases = VOICES[lang][1]
        reference = " ".join(phrases[item["index"]] for item in annotations["phrases"])
        audio, _rate = read_wav_mono(fixture)
        entry: dict = {}
        for condition, conditioned in (
            ("clean", audio),
            ("noise20db", add_noise(audio, 20.0)),
            ("noise10db", add_noise(audio, 10.0)),
        ):
            cond: dict = {}
            for label, model in models.items():
                hypothesis = transcribe(model, conditioned, language=lang)
                cond[label] = wer_cer(reference, hypothesis)
                cond[label]["hypothesis_excerpt"] = hypothesis[:120]
                print(
                    f"  {lang}/{condition}/{label}: wer {cond[label]['wer']:.3f} cer {cond[label]['cer']:.3f}"
                )
            entry[condition] = cond
        report["quality"][lang] = entry

    # hallucination probes: anything at all transcribed from speech-free input is fabrication
    rng = np.random.default_rng(7)
    probes = {
        "silence10s": np.zeros(10 * 16000, dtype=np.float32),
        "noise10s_moderate": (rng.standard_normal(10 * 16000).astype(np.float32) * 0.01),
        "noise10s_low": (rng.standard_normal(10 * 16000).astype(np.float32) * 0.001),
    }
    for probe_name, probe_audio in probes.items():
        probe_entry: dict = {}
        for label, model in models.items():
            text = transcribe(model, probe_audio, language=None)
            words = len(normalize(text))
            probe_entry[label] = {"fabricated_words": words, "text": text[:120]}
            print(f"  probe {probe_name}/{label}: fabricated {words} words {text[:60]!r}")
        report["hallucination"][probe_name] = probe_entry

    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"report written to {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
