# Security policy

## Reporting a vulnerability

Please do not open public issues for security vulnerabilities. Report them privately to the repository owner through GitHub's private vulnerability reporting for this repository, or through the contact listed in the repository profile. Include reproduction steps, the affected version or commit, and whether the issue requires local access, a malicious audio source, a network position, or a compromised dependency.

You can expect an acknowledgment within a few days. LinguaLive is a small independent project without a formal SLA, but security reports are treated as the highest-priority class of work.

## Security model summary

LinguaLive is designed around a small number of explicit guarantees:

- **No audio leaves the machine.** Loopback audio is captured and processed locally only. Recognized text is the only user content ever transmitted, and only after explicit first-run consent, only to the user-configured Azure Translator endpoint.
- **Fixed endpoint allowlist.** Translation traffic goes only to `api.cognitive.microsofttranslator.com` or `api-eur.cognitive.microsofttranslator.com`. Redirects are disabled. No user-controlled or content-controlled string can steer translation traffic to another host.
- **Key custody.** The Azure key is stored exclusively in Windows Credential Manager. It is never written to `config.json`, the SQLite database, logs, diagnostics, exports, or clipboard. Error reporting uses fixed safe codes (`auth_401`, `quota_exceeded`, ...) rather than provider response bodies, so keys and payload content cannot leak into logs.
- **Pinned model artifacts.** ASR/VAD models are downloaded only from the exact URLs in `models.lock.json`, and every file's size and SHA-256 is verified before first use. Runtime inference never downloads anything.
- **Frozen dependencies.** Installation uses `uv sync --frozen` against the committed lockfile; nothing floats to latest.
- **No telemetry, no update check, no account system, no network listener.** The application makes no inbound or unsolicited outbound connections of any kind.
- **Durable-before-next-stage storage.** Segment state is committed to SQLite before the next pipeline stage begins, which is a correctness property but also bounds the damage of process termination: recovery is replay from local durable state, never retransmission of ambiguous state.

## Scope boundaries

- The application does not implement DRM circumvention and must not be modified or documented for that purpose. It captures audio the operating system has already rendered audible to the user; bypassing content protection is explicitly out of scope.
- Reports, issues, and contributions must never include API keys, private transcript text, personal audio, or other secrets — use sanitized logs only.

## Known boundaries

- **Local data at rest is not encrypted.** Transcripts, recognized text, and queued audio PCM in `%LOCALAPPDATA%\LinguaLive` are protected only by normal Windows account isolation. Anyone with access to the user account or the disk can read them. BitLocker or equivalent disk encryption is the appropriate mitigation.
- **SQLite deletion is logical.** Deleted rows may persist in unallocated database pages until vacuum. If a session contained sensitive speech and physical erasure matters, delete the data directory entirely as documented in `docs/uninstall.md`.
- **The machine translation provider sees recognized text.** Microsoft operates Azure Translator under Microsoft's own terms. LinguaLive cannot enforce Microsoft-side retention behavior.
- **Loopback capture hears everything the output device plays.** While capture is active, all system audio on the selected endpoint is processed — including notification sounds, other applications, and voice calls. Pause capture when that matters.
- **Dependencies are pinned but not vendored.** Supply-chain integrity relies on the pinned lockfile plus the PyPI/Hugging Face distribution chain. Model artifacts are additionally hash-pinned by this project itself.

## Hardening evidence

The acceptance evidence ledger in `docs/acceptance-evidence.md` records which behavior is verified by automated tests, which by measured benchmarks (including a 4-hour continuous-operation soak), and which gates remain manual. Security-relevant defects found and fixed during hardening are listed in the commit history; the project practices defect-documenting regression tests, so most fixed defects carry a test that fails if the defect class returns.
