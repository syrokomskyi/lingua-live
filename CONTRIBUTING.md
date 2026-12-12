# Contributing

LinguaLive welcomes defect reports, measurements on other hardware, translations review, and focused pull requests. The project is intentionally narrow in scope — please read the scope section before proposing features.

## Scope discipline

LinguaLive deliberately does not include: microphone input, a hosted backend, accounts, telemetry, a local machine-translation model, a plugin platform, CUDA/PyTorch/Transformers dependencies, Docker, or a frozen executable build. Pull requests that add these will not merge regardless of implementation quality. If you need them, fork — the MIT license explicitly permits that.

Good first contributions: hardware-specific measurements, localization corrections (EN/DE/RU), documentation fixes, defect fixes with regression tests.

Fixture discipline: never submit copyrighted audio/video fixtures or secrets. Test fixtures must be self-generated or clearly licensed, with hashes documented in `fixtures/manifest.json`.

## Development setup

Requirements: Windows 10/11 x64, Python 3.12 x64, `uv`.

```powershell
git clone <repository-url>
cd lingua-live
uv sync --frozen
.venv\Scripts\python.exe scripts\download_models.py
```

Run the app from the checkout with `scripts\start.ps1`, or install shortcuts with `scripts\install.ps1`. The install is editable — it references the checkout, so source edits apply on the next application restart without reinstalling.

## The verification gate

Before committing anything, run:

```powershell
.venv\Scripts\python.exe scripts\check.py
```

This is the single gate: ruff lint, ruff format check, lockfile consistency, and the full pytest suite, with correct exit codes. Two process rules follow from hard-won experience:

1. Run the gate as a standalone command and look at its exit code. Never chain it through a pipe that swallows the exit status before deciding to commit.
2. Commit only after a confirmed zero exit.

## Testing expectations

- Defect fixes carry regression tests. The test should fail if the defect class returns — this is how the project's hardening phase accumulated its suite.
- Never make real Azure calls in tests. Azure-facing code is tested through fakes at the transport boundary. Live Azure validation happens only manually with a real key, as a separate acceptance gate.
- UI tests use the Qt offscreen platform (`QT_QPA_PLATFORM=offscreen` is set inside the test module). Offscreen has no font rasterization on some systems — prefer asserting geometry, structure, and state over rendered pixels.
- Hardware-dependent tests must skip cleanly when hardware or model artifacts are absent.

## Measurement culture

Claims about performance, stability, and latency are expected to be reproducible. The benchmark scripts (`scripts/measure_pipeline.py`, `scripts/soak_pipeline.py`, `scripts/analyze_soak.py`, `scripts/measure_asr_fixed_cost.py`) are the reference measurements; results live under `benchmarks/` with the raw JSON committed. If you change pipeline behavior, re-run the relevant measurement and include the numbers in the pull request.

## Commit style

Concise subject lines focused on why, not what. The repository history is the reference — read a few recent commits before writing yours. Do not commit secrets, keys, local user data, or anything under `%LOCALAPPDATA%\LinguaLive`. Commits stay local until a maintainer reviews; do not push to main directly.

## Code conventions

- Python 3.12, type-annotated, ruff-clean (both lint and format).
- No comments beyond what the codebase already practices; the code and tests carry the explanation.
- Compact code: collapse duplicate branches, avoid unnecessary nesting, reuse existing abstractions before adding new ones.
- Error handling at the right boundary: pipeline stages classify failures into safe codes at the transport boundary; inner layers raise normally.
- Anything written to logs or diagnostics must use fixed safe codes — never exception messages, never provider response bodies, never keys.
