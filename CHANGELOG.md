# Changelog

All notable changes to LinguaLive are documented here. Dates use UTC.

## [Unreleased]

### Added

- Windows/Python 3.12 source-distribution release candidate.
- WASAPI render-endpoint loopback capture with explicit gaps and no microphone fallback.
- Local Silero VAD segmentation and CPU faster-whisper Base/Small recognition using verified immutable artifacts.
- Durable SQLite stage handoff, startup recovery, bounded memory queues, session history, and atomic transcript projection.
- Azure Translator v3 BYOK integration with Windows Credential Manager, explicit consent, fixed endpoint allowlist, conservative rolling quota ledger, retry scheduling, `Retry-After`, circuit breaker, and provider-quota stop.
- Always-on-top subtitle overlay, tray controls, global shortcuts, onboarding, settings, history/retry, localization (EN/DE/RU), and manual TXT/MD/SRT/JSON export.
- PowerShell install/start scripts, model downloader, fixtures, calibration and pipeline measurement harnesses.
- Open-source preparation documents: MIT license text, Russian README, German quickstart, security/contributing/privacy/uninstall documentation, third-party inventory, CI, and acceptance evidence.

### Known release blockers

- Public release is not approved by the owner.
- Live Azure validation, human quality review, real playback capture, long soak, and final license verification remain blocked or incomplete.
- Current local performance evidence does not satisfy the real-time G13 target; see `docs/acceptance-evidence.md`.
