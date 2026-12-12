# LinguaLive v1.1 acceptance evidence

Date: 2026-12-12 UTC. Status: **release candidate implementation; not accepted for real-time release and not approved for publication**.

## Environment

- OS: Windows 11 10.0.26300 x64
- CPU: 11th Gen Intel Core i7-1165G7 @ 2.80 GHz, 4 physical / 8 logical cores
- Python: 3.12.10 x64; uv 0.13.14
- Runtime evidence versions: PySide6 6.9.3, faster-whisper 1.2.1, CTranslate2 4.9.2, ONNX Runtime 1.23.2, httpx 0.28.1, numpy 2.3.5, soxr 1.1.0
- Model revisions: faster-whisper-base `ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66`, faster-whisper-small `536b0662742c02347bc0e980a01041f333bce120`, silero-vad `57053ec6ef95ab4704d380e3ff5b98c2f093586c`
- Verification commands: `pytest -q`; `ruff check src tests scripts`; `ruff format --check src tests scripts`; local scripts in `scripts/`

## Gate summary

| Gate | Status | Evidence and limitations |
|---|---|---|
| G01 Install | **BLOCKED** | `scripts/install.ps1`, frozen `uv.lock`, hash-verified model downloader, shortcuts, and reinstall-preserving data layout exist. Automated tests parse all PowerShell scripts with the real PowerShell parser (zero parse errors), enforce the frozen-lockfile install path, and enforce console-free GUI launch. Live installer execution on the development machine (2026-12-12): dependencies synced from the frozen lockfile, 11 pinned model artifacts verified (0 re-downloaded), both shortcuts created — after fixing a real defect the live run exposed: `WScript.Shell.Save()` converts the destination path through the system ANSI codepage and fails on non-ANSI folder names such as a Cyrillic OneDrive-redirected Desktop (`Рабочий стол`); shortcuts are now written to an ASCII temp path and moved. Still open: clean-machine install/reinstall and first-run onboarding, which require a machine without the development environment. |
| G02 Onboarding | **BLOCKED** | First-run setup, F0 acknowledgement, consent, fixed demo sentence path, region/endpoint validation, and Windows Credential Manager storage are implemented and offscreen-tested. Human first-launch validation and a real invalid/valid key check were not performed. |
| G03 Audio | **BLOCKED** | WASAPI loopback implementation refuses microphone fallback and unit/integration tests cover conversion, VAD, gaps, pause/resume, and paced WAV input. Hardware path verified end-to-end on the development machine 2026-12-12 (`scripts/verify_loopback.py`, reproducible): real device enumeration (Realtek speakers, 48 kHz stereo), live loopback capture with zero read errors, mono mixing, resampling, and production-model transcription of physically captured audio — the captured speech matched the played fixture phrases exactly, with the RMS profile reproducing the fixture's speech/pause structure. Operational facts established: resampling happens inside the SpeechSegmenter (device rate is not assumed), and WASAPI loopback reads block while no application holds the render endpoint active — benign for captioning and already handled because pause_capture() closes the source, which unblocks the read. Still open and human: VLC/Chromium playback, device switch/unplug mid-capture, and endpoint validation on other hardware. |
| G04 Language/quality | **BLOCKED** | Real local Base/Small inference ran on self-generated en/de/ru fixtures with correct detected languages. Human semantic review, uk samples, real film dialogue, WER/CER, hallucination review, and long/short sample matrix are missing. |
| G05 Overlay | **BLOCKED** | Overlay modes, click-through/edit mode, no-focus flags, position/font/opacity/monitor settings, tray and shortcuts are implemented and offscreen-tested. Real normal/borderless fullscreen and DPI/keyboard-accessibility validation were not performed. |
| G06 Session | **BLOCKED** | Session generation guards, close/new-session behavior, monotonic timeline and pause gaps are implemented/tested in integration scope. Full launch/hide/pause/stop/exit/old-queue UX validation was not performed. |
| G07 Persistence | **PASS — automated** | Tests demonstrate atomic durable state transitions, PCM clearing, source-before-HTTP, automatic projection, deletion/locked-file rebuild behavior, and truthful partial status. The live integration path now records the durable-commit timestamp in the completion event and asserts commit→TXT projection below 1 s; a 100-segment rebuild also completes below 1 s. |
| G08 Crash | **PASS — automated** | Hard-exit subprocess tests cover kill after CAPTURED, RECOGNIZED, reservation/HTTP-success-before-commit ambiguity, and COMPLETE. Recovery preserves pending work without rerunning ASR, does not duplicate committed output, never refunds uncertain quota, and records `unknown_tail_gap`; the ambiguous-success test is intentionally conservative because the post-response pre-commit crash is indistinguishable from no response at the durable boundary. Exit-path semantics: both GUI exit paths (tray Exit and the post-exec catch-all) use ordered shutdown with wait=True — the owner accepted the exit-latency cost after measurement showed a median of 62 ms and a worst observed 125 ms for stop() during mid-capture steady state with in-flight work (5 runs, fast-fake transports; real-Azure in-flight HTTP adds typically a few hundred ms, worst case bounded by the 3 s per-producer join timeout). This eliminates the residual microseconds-window hole a wait=False exit used to leave for completions committing after session close. Ordered shutdown guarantees: producers drain first, the segmentation queue flushes the in-progress tail, and projection retires last, so completions inside the shutdown window still reach the transcript. Crash paths remain self-healing regardless: TRANSLATING reset, INTERRUPTED sweep reprojecting completed tails, and eligibility queries that do not filter on session state. |
| G09 Network | **BLOCKED** | Fake-transport tests cover transient failure, retry schedule, no fake output, identity-without-network, rate limit, and provider quota. Real disconnect/reconnect during playback was not performed. |
| G10 Cost | **PASS — automated/mock** | Automated tests cover the 80% warning, exact local cap boundary and next-attempt block, rolling-window expiry, failed/ambiguous retry charging, ledger survival across close/reopen with session deletion and profile/key rotation, clock rollback fail-closed behavior, provider 403001 stop, and 429 Retry-After. No real quota was burned, as required by the gate; this is not evidence about the live Azure service. |
| G11 Security | **BLOCKED** | Automated evidence now covers: exact-host endpoint allowlist positive/negative cases with invalid endpoint/region rejection; TLS `verify=True` and `follow_redirects=False` asserted at transport construction; redirect classified as BLOCKED; wire-contract payload minimization (exactly `[{"Text": ...}]`, no key in URL, no other payload fields); behavioral proof that error contracts never echo response-body content across 403/500/200/429 scenarios; consent-off means no translation call, and mid-session consent revocation stops new HTTP requests while the in-flight one finishes; real Windows Credential Manager roundtrip/delete with a disposable fake key; diagnostics payload proven free of region/profile/transcript/credential markers with recursive key-name scan; runtime events proven free of transcript text and credentials; static guard that logger calls never interpolate text/secret variables; automated tracked-file secret scan (private-key blocks, GitHub/OpenAI/AWS/Google/Slack token patterns, forbidden `.env` names) over `git ls-files`; `.gitignore` secret/data coverage. A real defect was found and fixed: the cached translation client was not invalidated when settings changed or consent was revoked, so a stale key/endpoint could keep being used — the client is now reset on both paths. Remaining human work: maintainer-reviewed final secret scan before publication, independent security review, and real-Azure validation (no live Azure call was made). |
| G12 Export | **PASS — automated** | The complete TXT/MD/SRT/JSON × target/source/bilingual matrix is tested for existence and mode-specific content, alongside UTF-8/unicode, incomplete warning, correct sequence/time, target filename, atomic projection, and no-key evidence. A deterministic traced-connection test commits a writer after the export read transaction starts and proves the manual export remains a consistent pre-write snapshot. |
| G13 Performance | **FAIL — DEGRADED/archive-capable** | See detailed measurements below. The 10-minute paced Base run completed all 160/160 utterances with no growing backlog, but p50 3.135 s and p95 4.552 s miss the <=2/<=4 s targets; 30/160 (18.75%) exceeded 4 s. Mean ASR RTF on reference speech was 1.399 and weighted RTF 1.291, above the <=0.8 target. |
| G14 Overload/storage | **PASS — automated/fault-injection** | Artificial slow ASR builds a durable CAPTURED backlog and drains FIFO; restart drains pending ASR without recapture; slow HTTP does not block ASR. Fault injection proves DB write failure and pending-PCM cap stop capture with visible archive errors, disk-full projection failure preserves SQLite/existing output, bounded queue overflow becomes an explicit capture gap, fair scheduling is unit-tested, and stale completions are filtered using the live capture clock carried in completion events. A real livelock defect was found and fixed: a CAPTURED segment whose pending PCM expired after the 24h cap kept its state and jammed the ASR queue in a hot spin, starving all later segments — expiry now transitions to terminal ASR_FAILED and the worker heals PCM-less zombies; the 24h PCM expiry itself is now covered by a dedicated test proving terminal state, event recording, and fresh-PCM survival. A second real defect was found and fixed in the same degradation path: overflow gap markers previously overtook up to a full queue of valid pre-drop audio through a priority side-channel, cutting the in-progress utterance at drop detection time (192ms instead of >=3200ms in the deterministic regression test); dropped-frame gaps now ride on the next enqueued frame so discontinuities apply exactly where they occur, and the control side-channel is deleted entirely. This is fault-injection evidence, not a 4-hour soak or physical RAM/disk exhaustion test. |
| G15 Soak | **PASS — automated, owner-interpreted** | 4 h paced playback completed 2026-12-12 02:01–06:05 UTC (`benchmarks/soak-4h-20261212-0201/`), full duration, `early_stop_reason: null`, 3772 segments with exact pacing. No unbounded growth, measured post-warmup (first quarter excluded): RSS slope **negative** at -17.6 MB/h (range 238–378 MB, final 320 MB); handles flat 340→340 (max 343); threads flat 25→25 (max 26). Queue bounded: pending depth max 7, normally 0–1. Zero error events and zero capture gaps in 4 h; transcript exactly consistent (3771 lines == 3771 COMPLETE segments at analysis time). Independent analyzer (`final-analysis.json`, not harness self-report) found one finding: 1 of 3772 segments still CAPTURED at process exit — the final in-flight tail, because one ASR inference (2.3–4 s fixed cost) outlasts the 3 s shutdown join deadline. Recovery probe on a copy of the real soak data (`recovery-probe.json`): after restart recovery **3772/3772 segments COMPLETE, zero data loss**. Owner decision 2026-12-12: the archive-complete criterion is interpreted under designed recovery semantics — zero-loss with in-flight tails materializing at next start — because strict terminal-at-exit is incompatible with fixed-cost ASR at any acceptable exit latency and buys no user-visible benefit. Transient-fault recovery is covered by G14 fault injection plus this soak-scale recovery proof. Revision caveat: the soak binary predates the same-day lifecycle fixes (shutdown drain, ordered producer/projection retirement, Unicode shortcut fix); those affect overflow/shutdown/exit paths, not steady-state leak/drift behavior, and no overflow occurred during the run, so the steady-state measurement stands. Known-gaps visibility is vacuous here (no gaps occurred) and verified in G14. |
| G16 Launch/UX | **BLOCKED** | Console-free shortcuts, one-instance lock, saved configuration, no runtime model download, EN/DE/RU resources, and offscreen UI tests exist. Automated localization guards now enforce identical key sets across EN/DE/RU, placeholder consistency, and bidirectional code/catalog correspondence with no dead keys; the guard immediately exposed real wiring defects — hardcoded English in the settings dialog title/note, tray status tooltip, and overlay original-mode prefix despite existing catalog keys — now fixed with offscreen behavioral tests in German. No 20-minute human trial or real launch UX validation was performed. |
| G17 Open-source | **BLOCKED** | MIT text, EN/RU README, DE quickstart, security/contributing/privacy/uninstall docs, CI, fixture/model manifests, and machine-assisted third-party inventory exist. Automated drift guards now enforce compliance-artifact accuracy: every locked package in `uv.lock` must appear in `THIRD_PARTY_NOTICES.md` with exact version and license metadata (this guard immediately found six missing non-Windows lock entries — cffi, cryptography, httpx2-jsfetch, jeepney, pycparser, secretstorage — which were added with verified PyPI license metadata), no stale rows are allowed, and fixture manifest SHA-256 hashes plus license/source fields are verified against reality with coverage enforcement for all media/annotation fixtures. Owner has not approved copyright holder/name; exact license texts and native-wheel obligations are not human-verified; the name “LinguaLive” has existing public project conflicts; binary redistribution is blocked. |
| G18 Actual Azure | **BLOCKED** | No real Azure call was made. Requires the user's authorized standalone Translator resource, portal confirmation of F0 SKU/region, explicit consent, and a deliberate live test. Synthetic/fake integration was not substituted for this gate. |

## Performance evidence

### ASR-only calibration

Commands used `python -m lingualive --benchmark fixtures/generated --calibrate` against local generated `de-short.wav`, `en-short.wav`, and `ru-short.wav`; outputs are `benchmarks/local-calibration.json` and `benchmarks/local-calibration-8t.json`.

| Profile | CPU threads | Mean RTF | Max RTF | Notes |
|---|---:|---:|---:|---|
| Base | 4 | 0.8337 | 1.2777 | borderline versus <=0.8 even on short files |
| Base | 8 | 0.8346 | 1.1600 | no useful scaling beyond 4 physical cores |
| Small | 4 | 2.3761 | 2.8927 | not real-time suitable on this machine |
| Small | 8 | 2.6248 | 2.9882 | worse; do not select for real-time here |

### Ten-minute paced local pipeline measurement

Command:

```powershell
.venv\Scripts\python.exe scripts/measure_pipeline.py --input fixtures/generated/en-dialogue-10min.wav --annotations fixtures/generated/en-dialogue-10min.annotations.json --source-lang en --asr-profile base --model-root "$env:LOCALAPPDATA/LinguaLive/models" --output benchmarks/local-latency-en-base-10min.json --timeout-extra 90
```

Fixture hashes:

- WAV, 26,923,020 bytes, SHA-256 `5163fe612e6cf2a7c119c98812c2c5287be4f177061fca4b519f5488d08d8df1`
- annotations, 18,408 bytes, SHA-256 `e782279641db585c1545e75a2adb30683166e8104efe47c79ecd6cd3990a9b24`

Results:

- duration 610.498 s; warm-up measured separately: 6.390 s
- expected semantic utterances: 160; completed: 160; missing: 0
- end-of-speech latency p50: **3.135 s**; p95: **4.552 s**; mean: 3.307 s; max: 5.333 s
- over 4 s: **30/160 = 18.75%**
- max pending depth: 2; last sampled pending depth: 1; max RSS: 388,444,160 bytes
- mean ASR elapsed: 2.326 s; p50 ASR elapsed: 2.094 s; max ASR elapsed: 4.406 s
- mean ASR RTF on reference speech: **1.399**; weighted: **1.291**

Measurement limitations:

- Completion uses source==target identity, so no Azure network latency or quota use is included; real end-to-end latency will be worse.
- It measures committed/displayable pipeline completion in a console harness, not final Qt paint time.
- The fixture is repetitive synthetic Windows TTS, not film dialogue. It does not prove quality or real playback capture.
- The measurement harness uses precise paced WAV timing. Earlier measurements inflated latency because plain Windows `sleep()` overshoot accumulated; those results were replaced.

### Latency budget breakdown (mean values, same 10-minute run)

| Component | Mean | Share | Interpretation |
|---|---:|---:|---|
| endpointing residual: reference speech end -> durable segment capture | **0.862 s** | ~26% | dominated by the 450 ms trailing-silence VAD endpoint plus frame/flush quantization |
| durable capture -> ASR start (queueing) | 0.066 s | ~2% | backlog-free operation; the durable handoff is not the bottleneck |
| ASR inference | **2.326 s** | ~70% | raw CPU-bound compute; mean reference speech length 1.80 s gives RTF ~1.3-1.4 |
| ASR end -> durable completion/projection | 0.053 s | ~2% | negligible |
| **total** | **3.307 s** | 100% | |

Decision-relevant implications, computed from these measurements:

- The non-ASR floor is ~0.98 s per utterance; even infinitely fast ASR cannot reach p50 2 s with the current endpointing configuration.
- **Correction of the earlier RTF framing**: a dedicated microbenchmark (`scripts/measure_asr_fixed_cost.py`) shows per-segment inference time is essentially *constant* regardless of speech duration — median elapsed ~3.8-4.3 s for nominal 1/2/4/5/8/16 s slices (measured while the CPU was contended; quiet-machine calibration runs show ~3.1-3.7 s, and the 10-minute pipeline mean of 2.326 s sits in the same fixed-cost band). Whisper-family encoders always process a fixed 30 s mel window, so a 1.6 s live-caption segment pays the same encoder cost as a 30 s one. "RTF" is therefore the wrong mental model for this workload: the binding constraint is a fixed per-segment encoder latency that already exceeds the entire 2 s p50 budget on this CPU, before endpointing and pipeline overhead. The earlier statement "RTF 0.57 would suffice" implicitly assumed proportional scaling, which does not exist here — even proportional-cost reduction to zero would not fix G13, because the cost does not scale with segment length in the first place; only a faster constant (hardware single-thread performance or a different model architecture) moves it.
- Pipeline architecture costs only ~4% overhead (queueing + completion tail); re-architecting storage/scheduling cannot fix G13. The only meaningful levers are endpointing tuning (trades latency against mid-sentence fragmentation; a spec-level decision), a faster ASR model/runtime or model architecture (outside the frozen v1.1 model scope), or a different hardware target.

Hardware-scaling estimate for the acceptance decision, derived from the fixed-cost measurement:

- The G13 latency budget leaves at most ~1.0 s for ASR per segment (2 s p50 minus the ~0.98 s non-ASR floor). The measured fixed per-segment cost on the i7-1165G7 is ~2.3-3.1 s on a quiet machine, so the target requires roughly a **2.3-3x faster fixed cost**.
- Thread count barely helps (4 -> 8 threads: ~9%), because the int8 encoder pass is dominated by per-core/memory throughput rather than parallel scaling. A high-end desktop CPU with ~2x per-core throughput would land near ~1.2-1.5 s fixed cost — still above the ~1.0 s budget even before endpointing.
- Honest consequence: within the frozen faster-whisper model scope, G13 is unlikely to be met by hardware upgrades alone on any near-term CPU. Realistically it requires either a model-architecture scope change (e.g. distilled/streaming architectures without a fixed 30 s window), or both a hardware upgrade and endpointing tuning (e.g. ~250 ms less trailing silence brings the non-ASR floor near ~0.6 s; combined with a ~2x-faster CPU the p50 lands near the target but not comfortably under it). These are spec-level trade-off decisions for the owner, not implementation gaps.

Conclusion: **G13 fails.** The product must be presented as degraded/archive-capable on this hardware, not real-time accepted. Base is the only plausible profile here; Small is substantially slower.

## Repository/test evidence snapshot

At the time of this document the local suite contained 86 automated tests covering audio conversion/VAD, segmentation/flush, durable storage, quota/retry policy, crash recovery, projection/export consistency and timing, UI offscreen behavior, model artifact validation, credential storage, scheduler fairness, slow-ASR/slow-HTTP overload isolation, recovery drain, bounded-queue gaps, storage-cap/disk/DB fault injection, security hygiene (secret scan, redaction, consent revocation, error-contract echo), third-party inventory/fixture-manifest drift guards, and pipeline integration with fake translation. Real-model tests require verified local artifacts and are skipped when unavailable. These tests are necessary evidence but do not prove blocked human/hardware/network gates.

## Publication blockers

1. Owner approval of copyright holder, project name, and publication.
2. Human verification of exact third-party license texts and native-wheel obligations, especially Qt/LGPL, soxr LGPL, PyAV/FFmpeg native binaries, and MPL-covered components.
3. Name-conflict decision: public search found existing projects named “LinguaLive”; no trademark clearance is claimed.
4. Real Azure F0 validation with an authorized key.
5. Human quality, playback, overlay, install, launch, and soak validation.
6. G13 performance is currently a failure on the measured i7-1165G7.
