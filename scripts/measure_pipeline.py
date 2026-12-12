#!/usr/bin/env python3
"""Measure local paced end-of-speech → committed/displayable latency.

This harness uses source==target identity completion, so it measures capture,
VAD, ASR, durable handoff, and projection without network or Azure quota. Live
Azure latency must be measured separately with an authorized key.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from lingualive.app import build_pipeline, load_runtime
from lingualive.audio import WavPcmSource
from lingualive.benchmark import percentile, read_wav_16k


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--annotations", type=Path, required=True, help="JSON with speech_ends_ms")
    parser.add_argument("--source-lang", required=True, choices=["en", "ru", "de", "uk"])
    parser.add_argument("--asr-profile", default="base", choices=["base", "small"])
    parser.add_argument("--model-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--timeout-extra", type=float, default=30.0)
    args = parser.parse_args()

    annotations = json.loads(args.annotations.read_text(encoding="utf-8"))
    speech_ends = [int(item) for item in annotations["speech_ends_ms"]]
    phrases = list(annotations.get("phrases", []))
    with tempfile.TemporaryDirectory(prefix="lingualive-measure-") as temp:
        data_dir = Path(temp)
        resources = load_runtime(
            data_dir=data_dir, model_root=args.model_root, asr_profile=args.asr_profile
        )
        resources.config.source_mode = args.source_lang
        resources.config.target_lang = args.source_lang
        resources.config.setup_complete = False
        resources.config.cloud_consent = False
        pipeline = build_pipeline(
            resources, audio_source_factory=lambda: WavPcmSource(args.input, paced=True)
        )
        session_id = pipeline.create_session("latency measurement")
        capture_started: list[float] = []
        completed: list[tuple[str, float]] = []
        captured_events: dict[str, float] = {}
        asr_starts: dict[str, float] = {}
        asr_ends: dict[str, tuple[float, float]] = {}
        depth_samples: list[int] = []
        rss_samples: list[int] = []
        process = psutil.Process()
        done = threading.Event()

        def listener(kind, payload):
            if kind == "capture_started":
                capture_started.append(float(payload["monotonic"]))
            elif kind == "captured":
                captured_events[str(payload["segment_id"])] = float(
                    payload.get("monotonic", time.monotonic())
                )
            elif kind == "asr_start":
                asr_starts[str(payload["segment_id"])] = float(
                    payload.get("monotonic", time.monotonic())
                )
            elif kind == "asr_end":
                asr_ends[str(payload["segment_id"])] = (
                    float(payload.get("monotonic", time.monotonic())),
                    float(payload.get("elapsed_seconds", 0.0)),
                )
            elif kind == "complete":
                completed.append((str(payload["segment_id"]), time.monotonic()))

        pipeline.subscribe(listener)
        pcm_warm, _ = read_wav_16k(args.input)
        warmup_started = time.perf_counter()
        resources.recognizer.recognize(pcm_warm[: 16000 * 2], source_mode=args.source_lang)
        warmup_seconds = time.perf_counter() - warmup_started

        def sampler():
            while not done.is_set():
                counts = resources.storage.session_counts(session_id)
                depth = (
                    counts["CAPTURED"]
                    + counts["RECOGNIZED"]
                    + counts["TRANSLATING"]
                    + counts["RETRY_WAIT"]
                )
                depth_samples.append(depth)
                rss_samples.append(process.memory_info().rss)
                time.sleep(0.2)

        pipeline.start_capture()
        sampler_thread = threading.Thread(target=sampler, daemon=True)
        sampler_thread.start()
        _, audio_seconds = read_wav_16k(args.input)
        deadline = time.monotonic() + audio_seconds + args.timeout_extra
        while time.monotonic() < deadline and len(completed) < len(speech_ends):
            time.sleep(0.1)
        done.set()
        sampler_thread.join(timeout=1)
        pipeline.stop(close_session=True, wait=True)
        segments = resources.storage.session_segments(session_id)
        by_id = {segment.id: segment for segment in segments}
        latencies = []
        misses = []
        start = capture_started[0] if capture_started else None
        ordered_completions = sorted(
            completed, key=lambda item: by_id[item[0]].sequence if item[0] in by_id else 999999
        )
        for index, speech_end_ms in enumerate(speech_ends):
            if start is None or index >= len(ordered_completions):
                misses.append(
                    {"index": index, "speech_end_ms": speech_end_ms, "reason": "missing completion"}
                )
                continue
            segment_id, completed_at = ordered_completions[index]
            segment = by_id.get(segment_id)
            if segment is None:
                misses.append(
                    {"index": index, "speech_end_ms": speech_end_ms, "reason": "missing segment"}
                )
                continue
            expected_at = start + speech_end_ms / 1000.0
            asr_end, asr_elapsed = asr_ends.get(segment_id, (None, None))
            latencies.append(
                {
                    "index": index,
                    "sequence": segment.sequence,
                    "reference_speech_end_ms": speech_end_ms,
                    "segment_speech_end_ms": segment.speech_end_ms,
                    "latency_seconds": completed_at - expected_at,
                    "capture_to_asr_start_seconds": (
                        asr_starts[segment_id] - captured_events[segment_id]
                    )
                    if segment_id in asr_starts and segment_id in captured_events
                    else None,
                    "asr_elapsed_seconds": asr_elapsed,
                    "asr_end_to_complete_seconds": (completed_at - asr_end) if asr_end else None,
                    "reference_speech_seconds": (
                        (
                            int(phrases[index]["reference_speech_end_ms"])
                            - int(phrases[index]["start_ms"])
                        )
                        / 1000.0
                        if index < len(phrases)
                        else None
                    ),
                }
            )
        values = [item["latency_seconds"] for item in latencies]
        for item in latencies:
            if item.get("reference_speech_seconds") and item.get("asr_elapsed_seconds"):
                item["asr_rtf_on_reference_speech"] = (
                    item["asr_elapsed_seconds"] / item["reference_speech_seconds"]
                )
            else:
                item["asr_rtf_on_reference_speech"] = None
        rtf_values = [
            item["asr_rtf_on_reference_speech"]
            for item in latencies
            if item["asr_rtf_on_reference_speech"] is not None
        ]
        result = {
            "schema": "lingualive/local-latency@1",
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "input": str(args.input),
            "source_lang": args.source_lang,
            "target_lang": args.source_lang,
            "profile": args.asr_profile,
            "completion_mode": "identity-no-network",
            "warmup_seconds": warmup_seconds,
            "audio_seconds": audio_seconds,
            "expected_utterances": len(speech_ends),
            "completed_utterances": len(values),
            "missing": misses,
            "latency_seconds": latencies,
            "p50_latency_seconds": percentile(values, 50),
            "p95_latency_seconds": percentile(values, 95),
            "mean_latency_seconds": statistics.mean(values) if values else None,
            "late_over_four_seconds": sum(1 for item in values if item > 4.0),
            "mean_asr_rtf_on_reference_speech": statistics.mean(rtf_values) if rtf_values else None,
            "weighted_asr_rtf_on_reference_speech": (
                sum(
                    item["asr_elapsed_seconds"]
                    for item in latencies
                    if item.get("asr_elapsed_seconds") is not None
                )
                / sum(
                    item["reference_speech_seconds"]
                    for item in latencies
                    if item.get("reference_speech_seconds")
                )
                if rtf_values
                else None
            ),
            "max_pending_depth": max(depth_samples) if depth_samples else 0,
            "last_pending_depth": depth_samples[-1] if depth_samples else 0,
            "max_rss_bytes": max(rss_samples) if rss_samples else None,
            "limitations": [
                "identity completion excludes Azure network latency",
                "synthetic TTS/reference annotations are not proof of real film dialogue quality",
            ],
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(
            json.dumps(
                {
                    k: result[k]
                    for k in [
                        "completed_utterances",
                        "expected_utterances",
                        "p50_latency_seconds",
                        "p95_latency_seconds",
                        "max_pending_depth",
                    ]
                },
                indent=2,
            )
        )
        resources.storage.close()
        return 0 if len(values) == len(speech_ends) else 2


if __name__ == "__main__":
    raise SystemExit(main())
