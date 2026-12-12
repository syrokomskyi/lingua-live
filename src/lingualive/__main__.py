"""Entry point: python -m lingualive."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from .app import repo_root, run_console, run_diagnostics, run_gui
from .benchmark import benchmark_fixture_dir
from .config import default_data_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="lingualive")
    parser.add_argument("--data-dir", type=Path, default=None, help="override local data directory")
    parser.add_argument(
        "--model-root", type=Path, default=None, help="override verified model directory"
    )
    parser.add_argument(
        "--console", action="store_true", help="run console vertical slice without desktop UI"
    )
    parser.add_argument(
        "--input", type=Path, default=None, help="PCM16 WAV fixture/input for console mode"
    )
    parser.add_argument("--fast", action="store_true", help="do not pace WAV input in real time")
    parser.add_argument(
        "--timeout", type=float, default=30.0, help="console mode maximum wait seconds"
    )
    parser.add_argument("--asr-profile", choices=["base", "small"], default=None)
    parser.add_argument("--diagnostics", action="store_true", help="write sanitized diagnostics")
    parser.add_argument("--diagnostics-output", type=Path, default=None)
    parser.add_argument("--benchmark", type=Path, default=None, metavar="FIXTURE_DIR")
    parser.add_argument(
        "--calibrate", action="store_true", help="compare Base and Small on benchmark fixtures"
    )
    parser.add_argument("--benchmark-output", type=Path, default=None)
    args = parser.parse_args(argv)

    data_dir = (args.data_dir or default_data_dir()).resolve()
    model_root = (args.model_root or data_dir / "models").resolve()
    if args.diagnostics:
        return run_diagnostics(data_dir, model_root, args.diagnostics_output)
    if args.benchmark or args.calibrate:
        fixture_dir = args.benchmark or (repo_root() / "fixtures" / "generated")
        profiles = ["base", "small"] if args.calibrate else [args.asr_profile or "base"]
        result = benchmark_fixture_dir(
            fixture_dir=fixture_dir,
            model_root=model_root,
            manifest_path=repo_root() / "models.lock.json",
            profiles=profiles,
            cpu_threads=max(4, min(8, (os.cpu_count() or 4))),
            output=args.benchmark_output,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.console:
        return run_console(
            data_dir=data_dir,
            model_root=model_root,
            input_wav=args.input,
            paced=not args.fast,
            asr_profile=args.asr_profile,
            timeout_seconds=args.timeout,
        )
    return run_gui(data_dir=data_dir, model_root=model_root)


if __name__ == "__main__":
    raise SystemExit(main())
