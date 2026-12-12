#!/usr/bin/env python3
"""Generate self-owned annotated TTS measurement fixtures on Windows."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np

EN_PHRASES = [
    "We will find a way.",
    "Do not open the door.",
    "I counted exactly forty two passengers.",
    "No, that is not what I meant.",
    "The train leaves in five minutes.",
    "She knows the truth about the signal.",
    "Wait here until I return.",
    "This plan is dangerous but necessary.",
    "Yes, I understand your warning.",
    "We must hurry before dawn.",
]

VOICES = {
    "en": ("Microsoft David Desktop", EN_PHRASES),
    "ru": (
        "Microsoft Irina Desktop",
        [
            "Мы найдём выход.",
            "Не открывай дверь.",
            "Я сосчитал ровно сорок два пассажира.",
            "Нет, я имел в виду другое.",
            "Поезд отправляется через пять минут.",
        ],
    ),
    "de": (
        "Microsoft Hedda Desktop",
        [
            "Wir werden einen Weg finden.",
            "Öffne die Tür nicht.",
            "Ich habe genau zweiundvierzig Passagiere gezählt.",
            "Nein, das habe ich nicht gemeint.",
            "Der Zug fährt in fünf Minuten ab.",
        ],
    ),
}


def synthesize_phrase(text: str, voice: str, output: Path) -> None:
    ps = (
        "Add-Type -AssemblyName System.Speech; "
        "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        f"$s.SelectVoice('{voice}'); "
        f"$s.SetOutputToWaveFile('{str(output).replace(chr(39), chr(39) + chr(39))}'); "
        f"$s.Speak('{text.replace(chr(39), chr(39) + chr(39))}'); "
        "$s.Dispose()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True, capture_output=True)


def read_wav(path: Path):
    with wave.open(str(path), "rb") as wav:
        return wav.getparams(), wav.readframes(wav.getnframes())


def pcm16_samples(raw: bytes) -> np.ndarray:
    return np.frombuffer(raw, dtype="<i2")


def last_voice_ms(raw: bytes, rate: int) -> int:
    samples = pcm16_samples(raw).astype(np.float32) / 32768.0
    window = max(1, int(rate * 0.01))
    last = 0
    for start in range(0, len(samples), window):
        chunk = samples[start : start + window]
        if len(chunk) and float(np.sqrt(np.mean(np.square(chunk)))) > 0.01:
            last = start + len(chunk)
    return round(last * 1000 / rate)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--language", default="en", choices=list(VOICES))
    parser.add_argument("--minutes", type=float, default=1.0)
    parser.add_argument("--pause-ms", type=int, default=1200)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    out_dir = root / "fixtures" / "generated"
    out_dir.mkdir(parents=True, exist_ok=True)
    voice, phrases = VOICES[args.language]
    with tempfile.TemporaryDirectory(prefix="lingualive-tts-") as temp:
        temp_dir = Path(temp)
        clips = []
        for index, phrase in enumerate(phrases):
            clip = temp_dir / f"phrase-{index}.wav"
            synthesize_phrase(phrase, voice, clip)
            params, raw = read_wav(clip)
            clips.append((params, raw, last_voice_ms(raw, params.framerate)))
        base_params = clips[0][0]
        if any(
            clip[0][:3] != base_params[:3] or clip[0].framerate != base_params.framerate
            for clip in clips
        ):
            raise RuntimeError("TTS clips have inconsistent WAV format")
        rate = base_params.framerate
        pause = np.zeros(int(rate * args.pause_ms / 1000), dtype="<i2").tobytes()
        cycle_ms = sum(len(raw) // 2 * 1000 // rate + args.pause_ms for _, raw, _ in clips)
        repetitions = max(1, int(np.ceil(args.minutes * 60_000 / cycle_ms)))
        output = out_dir / f"{args.language}-dialogue-{args.minutes:g}min.wav"
        annotations = {
            "schema": "lingualive/tts-annotations@1",
            "speech_ends_ms": [],
            "phrases": [],
        }
        chunks = []
        timeline = 0
        for _ in range(repetitions):
            for index, (_, raw, voice_end) in enumerate(clips):
                chunks.append(raw)
                chunks.append(pause)
                annotations["speech_ends_ms"].append(timeline + voice_end)
                annotations["phrases"].append(
                    {
                        "index": index,
                        "start_ms": timeline,
                        "reference_speech_end_ms": timeline + voice_end,
                    }
                )
                timeline += len(raw) // 2 * 1000 // rate + args.pause_ms
        with wave.open(str(output), "wb") as wav:
            wav.setnchannels(base_params.nchannels)
            wav.setsampwidth(base_params.sampwidth)
            wav.setframerate(rate)
            wav.writeframes(b"".join(chunks))
        annotation_path = out_dir / f"{args.language}-dialogue-{args.minutes:g}min.annotations.json"
        annotation_path.write_text(
            json.dumps(annotations, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        manifest_path = root / "fixtures" / "manifest.json"
        manifest = (
            json.loads(manifest_path.read_text(encoding="utf-8"))
            if manifest_path.exists()
            else {"schema": "lingualive/fixtures@1", "files": []}
        )
        for path, source in [
            (output, "self-generated annotated Windows TTS measurement fixture"),
            (annotation_path, "machine-generated speech-end annotations for local TTS fixture"),
        ]:
            rel = path.relative_to(root).as_posix()
            entry = {
                "path": rel,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "license": "self-generated local Windows TTS fixture; test use only",
                "source": source,
                "in_repo": "-10min" not in path.name,
            }
            manifest["files"] = [item for item in manifest["files"] if item.get("path") != rel] + [
                entry
            ]
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        print(
            json.dumps(
                {
                    "output": str(output),
                    "annotations": str(annotation_path),
                    "utterances": len(annotations["speech_ends_ms"]),
                    "duration_ms": timeline,
                },
                indent=2,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
