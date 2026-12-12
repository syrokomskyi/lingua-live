"""Application composition root."""

from __future__ import annotations

import json
import platform
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .audio import WasapiLoopbackSource, WavPcmSource
from .config import AppConfig, ConfigStore
from .contracts import CaptureStatus
from .credentials import CredentialStore, default_credential_store
from .export import rebuild_interrupted_projections
from .localization import tr
from .logging_config import setup_logging
from .models import load_manifest, require_verified_artifact, verify_artifact
from .pipeline import Pipeline
from .recognition import FasterWhisperRecognizer
from .storage import Storage
from .translation import AzureRequestContext, AzureTranslatorClient
from .vad import SileroOnnxVad


def repo_root() -> Path:
    cwd = Path.cwd()
    if (cwd / "models.lock.json").exists():
        return cwd
    return Path(__file__).resolve().parents[2]


@dataclass(slots=True)
class RuntimeResources:
    storage: Storage
    config: AppConfig
    credentials: CredentialStore
    recognizer: FasterWhisperRecognizer
    vad_factory: Any
    model_revision: str


def load_recognizer(
    *, asr_profile: str, cpu_threads: int, model_root: Path
) -> tuple[FasterWhisperRecognizer, str]:
    manifest = load_manifest(repo_root() / "models.lock.json")
    asr_id = f"faster-whisper-{asr_profile}"
    asr_artifact = manifest[asr_id]
    asr_dir = require_verified_artifact(asr_artifact, model_root)
    recognizer = FasterWhisperRecognizer(
        model_dir=asr_dir,
        profile=asr_profile,
        cpu_threads=cpu_threads,
        revision=asr_artifact.revision,
    )
    return recognizer, asr_artifact.revision


def load_runtime(
    *,
    data_dir: Path,
    model_root: Path,
    credentials: CredentialStore | None = None,
    asr_profile: str | None = None,
) -> RuntimeResources:
    config_store = ConfigStore(data_dir)
    config = config_store.load()
    if asr_profile:
        config.asr_profile = asr_profile
    storage = Storage(data_dir)
    storage.recover_startup()
    rebuild_interrupted_projections(storage)
    manifest = load_manifest(repo_root() / "models.lock.json")
    vad_artifact = manifest["silero-vad"]
    vad_dir = require_verified_artifact(vad_artifact, model_root)
    recognizer, revision = load_recognizer(
        asr_profile=config.asr_profile,
        cpu_threads=config.cpu_threads,
        model_root=model_root,
    )

    def vad_factory():
        return SileroOnnxVad(vad_dir / "silero_vad.onnx")

    return RuntimeResources(
        storage=storage,
        config=config,
        credentials=credentials or default_credential_store(),
        recognizer=recognizer,
        vad_factory=vad_factory,
        model_revision=revision,
    )


def build_translation_factory(config_getter: Callable[[], AppConfig], credentials: CredentialStore):
    # Reads the configuration through a getter at every call: settings replace
    # the AppConfig object rather than mutating it, so a closure over the
    # original instance keeps serving stale region/endpoint forever (proven
    # in live acceptance: fixed-phrase test passed while the pipeline kept
    # failing auth with the pre-settings region).

    def factory():
        config = config_getter()
        key = credentials.get_key(config.profile_id)
        if not key:
            return None
        return AzureTranslatorClient(
            AzureRequestContext(endpoint=config.endpoint, region=config.azure_region, key=key)
        )

    return factory


def should_auto_show_completion(
    *,
    segment_session_id: str,
    active_session_id: str | None,
    segment_end_ms: int,
    latest_capture_end_ms: int,
    max_age_ms: int = 8000,
) -> bool:
    if not active_session_id or segment_session_id != active_session_id:
        return False
    return latest_capture_end_ms - segment_end_ms <= max_age_ms


def build_pipeline(
    resources: RuntimeResources,
    *,
    audio_source_factory=None,
) -> Pipeline:
    return Pipeline(
        storage=resources.storage,
        config=resources.config,
        recognizer=resources.recognizer,
        vad_factory=resources.vad_factory,
        credential_store=resources.credentials,
        translation_client_factory=build_translation_factory(
            lambda: resources.config, resources.credentials
        ),
        audio_source_factory=audio_source_factory,
    )


def wasapi_factory(config_getter: Callable[[], AppConfig]):
    # Same live-config indirection as build_translation_factory: device
    # selection changed in settings must reach the next capture start.

    def factory():
        config = config_getter()
        device = int(config.audio_device_id) if config.audio_device_id is not None else None
        return WasapiLoopbackSource(device_index=device)

    return factory


def diagnostics_payload(data_dir: Path, model_root: Path) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "app": "LinguaLive",
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "machine": platform.machine(),
        "data_dir": str(data_dir),
    }
    try:
        import faster_whisper
        import httpx
        import numpy
        import onnxruntime
        import PySide6
        import soxr

        payload["dependencies"] = {
            "faster-whisper": faster_whisper.__version__,
            "onnxruntime": onnxruntime.__version__,
            "PySide6": PySide6.__version__,
            "numpy": numpy.__version__,
            "soxr": soxr.__version__,
            "httpx": httpx.__version__,
        }
    except Exception as exc:
        payload["dependencies_error"] = type(exc).__name__
    try:
        cfg = ConfigStore(data_dir).load()
        payload["config"] = {
            "locale": cfg.locale,
            "source_mode": cfg.source_mode,
            "target_lang": cfg.target_lang,
            "endpoint": cfg.endpoint,
            "region_configured": bool(cfg.azure_region),
            "setup_complete": cfg.setup_complete,
            "f0_acknowledged": cfg.f0_acknowledged,
            "cloud_consent": cfg.cloud_consent,
            "quota_cap_chars": cfg.quota_cap_chars,
            "asr_profile": cfg.asr_profile,
            "cpu_threads": cfg.cpu_threads,
        }
    except Exception as exc:
        payload["config_error"] = type(exc).__name__
    try:
        manifest = load_manifest(repo_root() / "models.lock.json")
        models = {}
        for artifact_id, artifact in manifest.items():
            ok, errors = verify_artifact(artifact, model_root)
            models[artifact_id] = {
                "verified": ok,
                "revision": artifact.revision,
                "errors": errors[:3],
            }
        payload["models"] = models
    except Exception as exc:
        payload["models_error"] = type(exc).__name__
    try:
        storage = Storage(data_dir)
        stats = storage.storage_stats()
        payload["storage"] = {
            "db_bytes": stats.db_bytes,
            "wal_bytes": stats.wal_bytes,
            "pending_pcm_bytes": stats.pending_pcm_bytes,
            "data_dir_bytes": stats.data_dir_bytes,
            "free_bytes": stats.free_bytes,
        }
        storage.close()
    except Exception as exc:
        payload["storage_error"] = type(exc).__name__
    payload["secret_fields"] = "redacted-by-design"
    return payload


def run_diagnostics(data_dir: Path, model_root: Path, output: Path | None = None) -> int:
    payload = diagnostics_payload(data_dir, model_root)
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8")
    print(text, end="")
    return 0


def run_console(
    *,
    data_dir: Path,
    model_root: Path,
    input_wav: Path | None,
    paced: bool,
    asr_profile: str | None,
    timeout_seconds: float,
) -> int:
    logger = setup_logging(data_dir)
    logger.info("console startup")
    try:
        resources = load_runtime(data_dir=data_dir, model_root=model_root, asr_profile=asr_profile)
    except Exception as exc:
        logger.warning("console startup blocked safe_code=%s", type(exc).__name__)
        print(f"startup blocked: {type(exc).__name__}: {exc}")
        return 4
    if input_wav:
        audio_factory = lambda: WavPcmSource(input_wav, paced=paced)  # noqa: E731
    else:
        audio_factory = wasapi_factory(lambda: resources.config)
    pipeline = build_pipeline(resources, audio_source_factory=audio_factory)
    session_id = pipeline.create_session()
    pipeline.start_capture()
    deadline = time.monotonic() + timeout_seconds
    settled_since: float | None = None
    try:
        while time.monotonic() < deadline:
            counts = resources.storage.session_counts(session_id)
            capture_done = (
                pipeline._capture_thread is not None and not pipeline._capture_thread.is_alive()
            )
            unresolved = (
                counts["CAPTURED"]
                + counts["TRANSLATING"]
                + counts["RECOGNIZED"]
                + counts["RETRY_WAIT"]
            )
            if capture_done and unresolved == 0:
                break
            if capture_done and not resources.config.can_send_cloud and counts["CAPTURED"] == 0:
                break
            if capture_done and unresolved == 0:
                settled_since = settled_since or time.monotonic()
                if time.monotonic() - settled_since > 1:
                    break
            time.sleep(0.1)
        counts = resources.storage.session_counts(session_id)
        session_dir = resources.storage.data_dir / "sessions" / session_id
        result = {
            "session_id": session_id,
            "counts": counts,
            "cloud": pipeline.cloud_status.value,
            "capture": pipeline.capture_status.value,
            "transcript": str(session_dir / f"transcript.{resources.config.target_lang}.txt"),
            "status": str(session_dir / "status.json"),
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if counts["CAPTURED"] == 0 else 2
    finally:
        pipeline.stop(close_session=True)
        resources.storage.close()


def run_gui(*, data_dir: Path, model_root: Path) -> int:
    from PySide6.QtCore import QLockFile, QObject, Signal
    from PySide6.QtWidgets import QApplication, QMessageBox

    from .ui.history import HistoryDialog
    from .ui.hotkeys import GlobalHotkeyFilter
    from .ui.onboarding import OnboardingDialog
    from .ui.overlay import OverlayWindow
    from .ui.settings import SettingsDialog
    from .ui.tray import TrayController

    data_dir.mkdir(parents=True, exist_ok=True)
    app = QApplication(sys.argv)
    app.setApplicationName("LinguaLive")
    app.setQuitOnLastWindowClosed(False)
    logger = setup_logging(data_dir)
    logger.info("gui startup")
    lock = QLockFile(str(data_dir / "lingualive.lock"))
    if not lock.tryLock(100):
        QMessageBox.warning(None, "LinguaLive", tr("en", "app.already_running"))
        return 3

    config_store = ConfigStore(data_dir)
    try:
        config = config_store.load()
    except Exception as exc:
        QMessageBox.warning(
            None,
            "LinguaLive",
            tr("en", "app.config_invalid", error=type(exc).__name__),
        )
        return 4
    storage = Storage(data_dir)
    credentials = default_credential_store()
    if not config.setup_complete:
        onboarding = OnboardingDialog(config, credentials, storage)
        if onboarding.exec() != OnboardingDialog.DialogCode.Accepted:
            storage.close()
            return 2
        config = onboarding.config
        config_store.save(config)
    try:
        resources = load_runtime(data_dir=data_dir, model_root=model_root, credentials=credentials)
    except Exception as exc:
        logger.warning("gui startup blocked safe_code=%s", type(exc).__name__)
        QMessageBox.warning(
            None,
            "LinguaLive",
            tr(config.locale, "app.startup_blocked", error=type(exc).__name__),
        )
        storage.close()
        return 4
    # load_runtime creates its own storage instance after the onboarding check;
    # use it as the single canonical runtime connection from here on.
    storage.close()
    storage = resources.storage

    class Bridge(QObject):
        event = Signal(str, dict)

    bridge = Bridge()
    pipeline = build_pipeline(
        resources, audio_source_factory=wasapi_factory(lambda: resources.config)
    )
    overlay = OverlayWindow(resources.config.overlay, locale=resources.config.locale)

    class DesktopController(QObject):
        def __init__(self):
            super().__init__()
            self.latest_capture_end = 0
            self.recent_phrases: list[dict[str, str]] = []
            self.previous_index: int | None = None
            self.tray = TrayController(
                resources.config.locale,
                {
                    "pause": self.pause,
                    "resume": self.resume,
                    "show": self.toggle_overlay,
                    "mode": self.cycle_mode,
                    "placement": self.cycle_placement,
                    "settings": self.settings,
                    "history": self.history,
                    "new": self.new_session,
                    "folder": self.open_folder,
                    "stopcloud": self.stop_cloud,
                    "exit": self.exit_app,
                },
            )
            self.hotkeys = GlobalHotkeyFilter()
            app.installNativeEventFilter(self.hotkeys)
            self._register_hotkeys()

        def _register_hotkeys(self):
            for action, callback in {
                "show": self.toggle_overlay,
                "pause": self.pause_or_resume,
                "mode": self.cycle_mode,
                "previous": self.show_previous,
                "history": self.history,
                "new_session": self.new_session,
                "export": self.export_active,
            }.items():
                shortcut = resources.config.shortcuts.get(action)
                if shortcut:
                    self.hotkeys.register(shortcut, callback)

        def handle(self, kind: str, payload: dict) -> None:
            if kind == "captured":
                self.latest_capture_end = max(
                    self.latest_capture_end, int(payload.get("end_ms", 0))
                )
            elif kind == "complete":
                segment = storage.get_segment(payload.get("segment_id", ""))
                if segment and segment.session_id == pipeline.active_session_id:
                    capture_end_ms = int(payload.get("capture_end_ms", self.latest_capture_end))
                    self.latest_capture_end = max(self.latest_capture_end, capture_end_ms)
                    phrase = {
                        "source": segment.source_text or "",
                        "target": segment.target_text or "",
                    }
                    self.recent_phrases.append(phrase)
                    self.recent_phrases = self.recent_phrases[-20:]
                    self.previous_index = None
                    if should_auto_show_completion(
                        segment_session_id=segment.session_id,
                        active_session_id=pipeline.active_session_id,
                        segment_end_ms=segment.end_ms,
                        latest_capture_end_ms=capture_end_ms,
                    ):
                        overlay.show_phrase(
                            source=phrase["source"], target=phrase["target"], stale=False
                        )
            elif kind in {
                "capture_error",
                "archive_error",
                "export_error",
                "translation_failed",
                "cloud_blocked",
                "quota_warning",
            }:
                safe_code = str(payload.get("safe_code", kind))[:120]
                logger.warning("runtime event=%s safe_code=%s", kind, safe_code)
                self.tray.show_message("LinguaLive", safe_code)
            self.tray.set_status(
                pipeline.capture_status.value, pipeline.cloud_status.value, pipeline.archive_status
            )

        def pause(self):
            pipeline.pause_capture()

        def resume(self):
            pipeline.resume_capture()

        def pause_or_resume(self):
            if pipeline.capture_status == CaptureStatus.LISTENING:
                self.pause()
            else:
                self.resume()

        def toggle_overlay(self):
            overlay.setVisible(not overlay.isVisible())

        def cycle_mode(self):
            mode = overlay.cycle_mode()
            resources.config.overlay["mode"] = mode
            config_store.save(resources.config)

        def cycle_placement(self):
            placement = overlay.cycle_placement()
            resources.config.overlay["placement"] = placement
            config_store.save(resources.config)

        def show_previous(self):
            if not self.recent_phrases:
                return
            if self.previous_index is None:
                self.previous_index = max(0, len(self.recent_phrases) - 2)
            else:
                self.previous_index = max(0, self.previous_index - 1)
            phrase = self.recent_phrases[self.previous_index]
            overlay.show_phrase(source=phrase["source"], target=phrase["target"], stale=False)

        def export_active(self):
            if not pipeline.active_session_id:
                return
            from .export import export_session

            try:
                overlay_mode = str(resources.config.overlay.get("mode", "target"))
                export_mode = "source" if overlay_mode == "original" else overlay_mode
                if export_mode not in {"target", "source", "bilingual"}:
                    export_mode = "target"
                path = export_session(
                    storage,
                    session_id=pipeline.active_session_id,
                    destination=data_dir / "exports",
                    fmt="txt",
                    mode=export_mode,
                )
                self.tray.show_message(
                    "LinguaLive",
                    tr(resources.config.locale, "tray.msg.export_written", name=path.name),
                )
            except Exception as exc:
                self.tray.show_message(
                    "LinguaLive",
                    tr(resources.config.locale, "tray.msg.export_failed", error=type(exc).__name__),
                )

        def begin_recognizer_swap(self):
            desired = (resources.config.asr_profile, int(resources.config.cpu_threads))

            def work():
                try:
                    recognizer, revision = load_recognizer(
                        asr_profile=desired[0],
                        cpu_threads=desired[1],
                        model_root=model_root,
                    )
                except Exception as exc:
                    logger.warning("asr swap failed safe_code=%s", type(exc).__name__)
                    return
                current = (resources.config.asr_profile, int(resources.config.cpu_threads))
                if current != desired:
                    return
                pipeline.recognizer = recognizer
                resources.recognizer = recognizer
                resources.model_revision = revision
                logger.info("asr recognizer swapped profile=%s", desired[0])

            threading.Thread(target=work, daemon=True, name="asr-recognizer-swap").start()

        def settings(self):
            old_target = resources.config.target_lang
            storage_region_before = resources.config.azure_region
            endpoint_before = resources.config.endpoint
            asr_before = (resources.config.asr_profile, int(resources.config.cpu_threads))
            dialog = SettingsDialog(resources.config, resources.credentials, storage)
            if dialog.exec() == SettingsDialog.DialogCode.Accepted:
                resources.config = dialog.config
                config_store.save(resources.config)
                pipeline.config = resources.config
                pipeline.reset_translation_client()
                overlay.apply_display_config(resources.config.overlay)
                self.hotkeys.unregister_all()
                self._register_hotkeys()
                if (
                    resources.config.azure_region != storage_region_before
                    or resources.config.endpoint != endpoint_before
                ):
                    storage.set_provider_quota_exhausted(False)
                if (resources.config.asr_profile, int(resources.config.cpu_threads)) != asr_before:
                    self.begin_recognizer_swap()
                if resources.config.target_lang != old_target:
                    self.new_session()

        def history(self):
            dialog = HistoryDialog(storage, resources.config.locale)
            dialog.exec()

        def new_session(self):
            pipeline.new_session()
            self.latest_capture_end = 0
            self.recent_phrases.clear()
            self.previous_index = None
            overlay.clear_text()

        def open_folder(self):
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices

            QDesktopServices.openUrl(QUrl.fromLocalFile(str(data_dir)))

        def stop_cloud(self):
            resources.config.cloud_consent = False
            config_store.save(resources.config)
            pipeline.config = resources.config
            pipeline.reset_translation_client()
            self.tray.show_message("LinguaLive", tr(resources.config.locale, "tray.msg.stopcloud"))

        def exit_app(self):
            pipeline.pause_capture()
            pipeline.stop(close_session=True)
            self.hotkeys.unregister_all()
            app.quit()

    controller = DesktopController()
    bridge.event.connect(controller.handle)
    pipeline.subscribe(lambda kind, payload: bridge.event.emit(kind, payload))
    pipeline.create_session()
    overlay.show()
    pipeline.start_capture()
    controller.tray.set_status(
        pipeline.capture_status.value, pipeline.cloud_status.value, pipeline.archive_status
    )
    code = app.exec()
    pipeline.stop(close_session=True)
    storage.close()
    lock.unlock()
    return int(code)
