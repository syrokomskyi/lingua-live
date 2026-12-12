#!/usr/bin/env python3
"""Long-running paced soak measurement for the local pipeline.

Loops a paced WAV input through capture -> VAD -> ASR -> durable storage ->
identity completion -> projection for hours and records time-series telemetry:
RSS, threads, handles, queue depth, throughput, queueing delay, and ASR time.
Identity completion means no network or Azure quota is involved; this is
stability evidence, not Azure validation.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import threading
import time
from pathlib import Path

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from lingualive.app import build_pipeline, load_runtime
from lingualive.audio import WavPcmSource
from lingualive.benchmark import percentile, read_wav_16k


def linear_slope(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 2 or len(xs) != len(ys):
        return None
    mean_x = statistics.mean(xs)
    mean_y = statistics.mean(ys)
    denom = sum((x - mean_x) ** 2 for x in xs)
    if denom == 0:
        return None
    return sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True)) / denom


def windowed_stats(
    samples: list[tuple[float, float]], window_seconds: float
) -> list[dict[str, float | int | None]]:
    if not samples:
        return []
    start = samples[0][0]
    windows: dict[int, list[float]] = {}
    for t, value in samples:
        windows.setdefault(int((t - start) // window_seconds), []).append(value)
    result = []
    for index in sorted(windows):
        values = windows[index]
        result.append(
            {
                "window_index": index,
                "window_start_seconds": index * window_seconds,
                "count": len(values),
                "p50": percentile(values, 50),
                "p95": percentile(values, 95),
                "mean": statistics.mean(values),
                "max": max(values),
            }
        )
    return result


def prevent_sleep() -> bool:
    """Best-effort Windows execution-state keepawake for uninterrupted measurement."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        ctypes.windll.kernel32.SetThreadExecutionState(
            0x80000003
        )  # ES_CONTINUOUS|ES_SYSTEM_REQUIRED
        return True
    except Exception:
        return False


def release_sleep_prevention() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)  # ES_CONTINUOUS
    except Exception:
        pass


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--source-lang", required=True, choices=["en", "ru", "de", "uk"])
    parser.add_argument("--asr-profile", default="base", choices=["base", "small"])
    parser.add_argument("--model-root", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--duration-minutes", type=float, default=240.0)
    parser.add_argument("--sample-interval-seconds", type=float, default=30.0)
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    sleep_prevented = prevent_sleep()
    data_dir = args.output_dir / "data"
    telemetry_path = args.output_dir / "telemetry.jsonl"
    report_path = args.output_dir / "soak-report.json"

    resources = load_runtime(
        data_dir=data_dir, model_root=args.model_root, asr_profile=args.asr_profile
    )
    resources.config.source_mode = args.source_lang
    resources.config.target_lang = args.source_lang
    resources.config.setup_complete = False
    resources.config.cloud_consent = False
    pipeline = build_pipeline(
        resources, audio_source_factory=lambda: WavPcmSource(args.input, paced=True, loop=True)
    )
    session_id = pipeline.create_session(f"soak {args.duration_minutes}min")

    process = psutil.Process()
    stop = threading.Event()
    wall_start = time.monotonic()
    captured_at: dict[str, float] = {}
    queue_wait_samples: list[tuple[float, float]] = []
    asr_elapsed_samples: list[tuple[float, float]] = []
    completion_times: list[float] = []
    event_counts: dict[str, int] = {}

    def listener(kind, payload):
        event_counts[kind] = event_counts.get(kind, 0) + 1
        if kind == "captured":
            captured_at[str(payload["segment_id"])] = float(
                payload.get("monotonic", time.monotonic())
            )
        elif kind == "asr_start":
            segment_id = str(payload["segment_id"])
            start_mono = float(payload.get("monotonic", time.monotonic()))
            if segment_id in captured_at:
                queue_wait_samples.append(
                    (start_mono - wall_start, start_mono - captured_at[segment_id])
                )
        elif kind == "asr_end":
            asr_elapsed_samples.append(
                (time.monotonic() - wall_start, float(payload.get("elapsed_seconds", 0.0)))
            )
        elif kind == "complete":
            completion_times.append(time.monotonic() - wall_start)

    pipeline.subscribe(listener)

    pcm_warm, _ = read_wav_16k(args.input)
    warmup_started = time.perf_counter()
    resources.recognizer.recognize(pcm_warm[: 16000 * 2], source_mode=args.source_lang)
    warmup_seconds = time.perf_counter() - warmup_started

    def sample() -> None:
        counts = resources.storage.session_counts(session_id)
        db_path = data_dir / "history.sqlite3"
        wal_path = data_dir / "history.sqlite3-wal"
        row = {
            "t_rel_seconds": round(time.monotonic() - wall_start, 3),
            "rss_bytes": process.memory_info().rss,
            "threads": process.num_threads(),
            "handles": process.num_handles() if hasattr(process, "num_handles") else None,
            "pending": counts.get("pending", 0),
            "completed_total": len(completion_times),
            "state_counts": {k: v for k, v in counts.items() if isinstance(v, int)},
            "capture_status": str(pipeline.capture_status),
            "db_bytes": db_path.stat().st_size if db_path.exists() else 0,
            "wal_bytes": wal_path.stat().st_size if wal_path.exists() else 0,
        }
        with telemetry_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")

    def sampler() -> None:
        while not stop.is_set():
            try:
                sample()
            except Exception as exc:  # telemetry must never kill the soak
                with telemetry_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"sampler_error": type(exc).__name__}) + "\n")
            stop.wait(args.sample_interval_seconds)

    wall_start = time.monotonic()
    pipeline.start_capture()
    sampler_thread = threading.Thread(target=sampler, daemon=True)
    sampler_thread.start()

    duration_seconds = args.duration_minutes * 60.0
    early_stop_reason = None
    while time.monotonic() - wall_start < duration_seconds:
        time.sleep(1.0)
        if event_counts.get("capture_error", 0) or event_counts.get("archive_error", 0):
            early_stop_reason = "capture or archive error stopped the soak early"
            break

    stop.set()
    sampler_thread.join(timeout=2)
    pipeline.stop(close_session=True, wait=True)
    duration_actual = time.monotonic() - wall_start

    telemetry = []
    if telemetry_path.exists():
        for line in telemetry_path.read_text(encoding="utf-8").splitlines():
            try:
                telemetry.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    samples = [row for row in telemetry if "rss_bytes" in row]
    times = [row["t_rel_seconds"] for row in samples]
    rss = [row["rss_bytes"] for row in samples]
    threads = [row["threads"] for row in samples]
    handles = [row["handles"] for row in samples if row.get("handles") is not None]
    pending = [row["pending"] for row in samples]

    def mean_window(values: list[float], ts: list[float], lo: float, hi: float) -> float | None:
        selected = [v for v, t in zip(values, ts, strict=True) if lo <= t < hi]
        return statistics.mean(selected) if selected else None

    first_hour_rss = mean_window(rss, times, 0, 3600)
    last_hour_rss = mean_window(rss, times, max(0, duration_actual - 3600), duration_actual + 1)
    segments = resources.storage.session_segments(session_id)
    states: dict[str, int] = {}
    for segment in segments:
        states[str(segment.state)] = states.get(str(segment.state), 0) + 1

    slope = linear_slope(times, rss)
    warmup_cutoff = duration_actual * 0.25
    steady_times = [t for t in times if t >= warmup_cutoff]
    steady_rss = [v for v, t in zip(rss, times, strict=True) if t >= warmup_cutoff]
    steady_slope = linear_slope(steady_times, steady_rss)
    report = {
        "schema": "lingualive/soak@1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "input": str(args.input),
        "looping": True,
        "source_lang": args.source_lang,
        "target_lang": args.source_lang,
        "profile": args.asr_profile,
        "completion_mode": "identity-no-network",
        "warmup_seconds": warmup_seconds,
        "duration_target_seconds": duration_seconds,
        "duration_actual_seconds": duration_actual,
        "completed_full_duration": early_stop_reason is None
        and duration_actual >= duration_seconds,
        "early_stop_reason": early_stop_reason,
        "completions": len(completion_times),
        "throughput_per_hour": (
            len(completion_times) / (duration_actual / 3600.0) if duration_actual else 0
        ),
        "terminal_state_counts": states,
        "event_counts": event_counts,
        "capture_gaps": event_counts.get("capture_gap", 0),
        "archive_errors": event_counts.get("archive_error", 0),
        "asr_errors": event_counts.get("asr_error", 0),
        "rss_start_bytes": rss[0] if rss else None,
        "rss_end_bytes": rss[-1] if rss else None,
        "rss_max_bytes": max(rss) if rss else None,
        "rss_first_hour_mean_bytes": first_hour_rss,
        "rss_last_hour_mean_bytes": last_hour_rss,
        "rss_slope_bytes_per_hour": (slope * 3600) if slope is not None else None,
        "rss_slope_after_first_quarter_bytes_per_hour": (
            (steady_slope * 3600) if steady_slope is not None else None
        ),
        "sleep_prevented": sleep_prevented,
        "threads_max": max(threads) if threads else None,
        "threads_end": threads[-1] if threads else None,
        "handles_max": max(handles) if handles else None,
        "handles_end": handles[-1] if handles else None,
        "db_bytes_end": samples[-1].get("db_bytes") if samples else None,
        "wal_bytes_max": max((row.get("wal_bytes") or 0) for row in samples) if samples else None,
        "pending_max": max(pending) if pending else None,
        "pending_end": pending[-1] if pending else None,
        "hourly_queue_wait_seconds": windowed_stats(queue_wait_samples, 3600),
        "hourly_asr_elapsed_seconds": windowed_stats(asr_elapsed_samples, 3600),
        "limitations": [
            "identity completion excludes Azure network and quota behavior",
            "looped synthetic TTS input is not real film dialogue",
            "single-process evidence; not a clean-machine multi-user scenario",
        ],
    }
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "duration_actual_seconds": report["duration_actual_seconds"],
                "completions": report["completions"],
                "rss_max_bytes": report["rss_max_bytes"],
                "rss_slope_bytes_per_hour": report["rss_slope_bytes_per_hour"],
                "pending_max": report["pending_max"],
                "archive_errors": report["archive_errors"],
                "early_stop_reason": report["early_stop_reason"],
            },
            indent=2,
        )
    )
    resources.storage.close()
    release_sleep_prevention()
    return 0 if report["completed_full_duration"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
