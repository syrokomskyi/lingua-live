# LinguaLive

[![windows-ci](https://github.com/syrokomskyi/lingua-live/actions/workflows/ci.yml/badge.svg)](https://github.com/syrokomskyi/lingua-live/actions/workflows/ci.yml)
LinguaLive is a compact Windows desktop application for live subtitle translation. It captures sound already playing through a Windows output device, recognizes speech locally on the CPU, and translates recognized text through the user's own Microsoft Azure Translator resource.

The project is intentionally narrow in scope: no microphone input, no hosted backend, no account system, no telemetry, no local machine-translation model, and no plugin platform.

Русская версия: [README.ru.md](README.ru.md)

![The subtitle feed in bilingual mode: translation on the left, recognized original on the right](docs/images/overlay-feed.png)

## What it does

- Captures Windows render-endpoint loopback audio with WASAPI; it never uses a microphone.
- Segments speech locally with the pinned Silero VAD ONNX artifact.
- Recognizes speech locally with pinned faster-whisper Small or Base multilingual INT8 models.
- Stores every durable stage in SQLite before proceeding to the next stage.
- Sends only recognized source text to Azure Translator, only after explicit user consent.
- Preserves untranslated work across network failure, application restart, and process termination.
- Writes an automatic target-language TXT transcript and manual TXT/Markdown/SRT/JSON exports.
- Shows subtitles in a click-through, always-on-top scrolling feed — see below.
- Provides tray controls, session history, retry, localization (EN/DE/RU), and global shortcuts.

## The subtitle overlay

The overlay is a full-width scrolling feed occupying half the screen height, anchored to the bottom or top edge of the monitor. New phrases appear at the bottom and older rows move up; rows leave only when the panel is full, so reading time is bounded by scroll capacity, not by a disappearance timer. The window height grows as needed to fit at least five rows at the configured font size.

Three content modes cycle from the tray or a hotkey:

- **target** — translation only
- **original** — recognized source only
- **bilingual** — two columns: translation on the left, original on the right

The overlay is transparent to mouse input at the OS level: clicks, scrolling, and selection pass through to the windows beneath it. Background opacity is adjustable from fully transparent to nearly solid. Placement (top/bottom), monitor, font size, opacity, and mode are all configurable.

## Default global shortcuts

| Shortcut | Action |
| --- | --- |
| `Ctrl+Alt+L` | Show/hide the overlay |
| `Ctrl+Alt+P` | Pause/resume capture |
| `Ctrl+Alt+B` | Cycle overlay mode (target/original/bilingual) |
| `Ctrl+Alt+R` | Recall the previous phrase |
| `Ctrl+Alt+H` | Open session history |
| `Ctrl+Alt+N` | Start a new session |
| `Ctrl+Alt+E` | Export the active session |

All shortcuts are reassignable in Settings.

## Important privacy and cost boundaries

Audio never leaves the machine. Recognized text may contain private speech or copyrighted dialogue and is sent only to the configured Microsoft Azure Translator endpoint after explicit consent. No text is sent before first-run setup and consent.

LinguaLive does not include or proxy an API key. Every user must create and control their own standalone Azure Translator resource. The application is designed around the free F0 tier, but a key alone cannot prove the SKU. The user must confirm the SKU and region in the Azure portal. The local conservative ledger caps usage at no more than 1.8 million characters per rolling 31 days; it does not reset when a session, key, or installation is removed.

See `docs/privacy.md` for the full data-flow description and `SECURITY.md` for the security model.

## Requirements

- Windows 10/11 x64
- Python 3.12 x64
- `uv`
- Approximately 700 MB free disk space for both ASR model profiles and runtime files
- A user-owned Azure Translator resource and key for translation

CPU-only dependencies are used. CUDA, PyTorch, Transformers, Docker, a local server, and a monolithic frozen executable are intentionally not part of this release.

## Performance expectations

End-to-end caption latency depends almost entirely on CPU compute throughput. Whisper-family ASR processes every speech segment through a fixed 30-second encoder window, so each recognized segment costs a fixed amount of compute regardless of its length — short utterances are not cheaper than long ones.

Measured on a mobile quad-core i7-1165G7 with the Base profile: mean end-to-end latency about 3.3 s (p50 about 3.1 s). That is usable for archive-style viewing and post-hoc transcripts, but it is not real-time on this hardware class. Desktop CPUs with stronger per-core performance reduce the fixed per-segment cost; the Small profile is substantially slower than Base on mobile-class CPUs and is not recommended there. See `docs/acceptance-evidence.md` for the full measurements.

## Install from source

PowerShell:

```powershell
cd <this-repository>
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

The installer:

1. verifies Python 3.12 and `uv`;
2. installs frozen dependencies with `uv sync --frozen`;
3. downloads pinned model artifacts only from the URLs in `models.lock.json`;
4. verifies every model file size and SHA-256 before use;
5. creates console-free Start Menu and Desktop shortcuts to the local checkout.

Existing user data in `%LOCALAPPDATA%\LinguaLive` is preserved during reinstall. Models are not stored in Git and are not downloaded again at application runtime. Uninstall instructions are in `docs/uninstall.md`.

## Azure Translator setup

1. Open the Azure portal and create a standalone **Translator** resource. Do not create a Speech Services or multi-service resource — the key type must be Text Translation.
2. Select the free **F0** tier if that is the intended usage and confirm the SKU yourself.
3. Record the resource region and one key.
4. On first launch, enter the region and key, choose the global or European endpoint, acknowledge the F0 warning, and explicitly consent to sending recognized text.
5. Use the fixed demo-sentence test if desired. It consumes a tiny amount of quota and is never a substitute for checking the real resource in the portal.

Detailed step-by-step instructions are in `docs/azure-setup.md`.

## Run

Use the created shortcut, or:

```powershell
scripts\start.ps1
```

Console/fixture mode for development:

```powershell
.venv\Scripts\python.exe -m lingualive --console --input fixtures\generated\en-short.wav --fast
```

Sanitized diagnostics:

```powershell
.venv\Scripts\python.exe -m lingualive --diagnostics --diagnostics-output diagnostics.json
```

Verifying real audio hardware end-to-end (plays a short test phrase through the speakers, captures it through the real WASAPI loopback, transcribes it with the production model):

```powershell
.venv\Scripts\python.exe scripts\verify_loopback.py
```

## Development verification

The single verification gate — lint, format, lockfile consistency, and the full test suite with correct exit codes:

```powershell
.venv\Scripts\python.exe scripts\check.py
```

Some tests use real local model artifacts when they are already installed and skip them otherwise. Real Windows audio playback, human quality review, the 4-hour soak, and live authorized Azure validation are separate acceptance gates and are not claimed by unit tests.

Performance and stability measurements are reproducible: `scripts/measure_pipeline.py` runs the paced end-to-end latency benchmark, `scripts/soak_pipeline.py` runs the multi-hour stability soak with telemetry, `scripts/analyze_soak.py` independently audits a soak archive for completeness, and `scripts/measure_asr_fixed_cost.py` demonstrates the fixed per-segment ASR cost that drives the latency numbers. Results are written under `benchmarks/`.

See `CONTRIBUTING.md` for the development workflow.

## Repository layout

- `src/lingualive/` — application source
- `tests/` — automated tests
- `scripts/` — install, model download, smoke, and measurement scripts
- `models.lock.json` — immutable model artifact URLs, revisions, sizes, hashes, and license metadata
- `fixtures/` — self-generated test fixtures and their hash/license manifest
- `docs/` — setup, privacy, acceptance, and open-source documentation

## License

The LinguaLive source code is distributed under the MIT license; see `LICENSE`. Third-party dependencies and models remain under their own licenses; see `THIRD_PARTY_NOTICES.md`.
