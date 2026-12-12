# Contributing

LinguaLive is currently being prepared as an open-source release candidate and is not yet accepting public contributions. This document defines the intended contribution baseline.

## Before submitting changes

- Open an issue describing the bug or narrowly scoped feature first.
- Do not expand the product into a plugin platform, hosted service, local translation engine, cloud ASR service, or multi-platform framework.
- Do not submit copyrighted audio/video fixtures or secrets. Use self-generated or clearly licensed fixtures and document hashes in `fixtures/manifest.json`.
- Keep runtime dependencies CPU-only and compatible with Windows/Python 3.12.

## Development checks

```powershell
uv sync --frozen
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe -m ruff check src tests scripts
.venv\Scripts\python.exe -m ruff format --check src tests scripts
```

Real model tests skip if verified model artifacts are unavailable. They do not substitute for human playback, translation-quality, Azure, or long-soak acceptance gates.

## Commit and review expectations

- One logical change per commit.
- Include tests for behavioral changes.
- Never commit API keys, user transcripts, personal audio, local SQLite data, downloaded models, or runtime exports.
- Preserve durable-state semantics: persisted stage data must not be lost silently, and uncertain quota use is never refunded.

## Licensing

By contributing after public release, contributors are expected to license their contributions under the project's MIT license. Confirm the final contributor terms with the owner before opening the repository.
