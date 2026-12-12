"""First-run setup and explicit Azure consent."""

from __future__ import annotations

import copy
import uuid

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from lingualive.audio import WasapiLoopbackSource
from lingualive.config import MAX_LOCAL_QUOTA_CHARS, AppConfig
from lingualive.contracts import FIXED_TEST_TEXT, TranslationSuccess
from lingualive.credentials import CredentialStore
from lingualive.localization import tr
from lingualive.quota import QuotaGuard
from lingualive.storage import Storage
from lingualive.translation import AzureRequestContext, AzureTranslatorClient


class OnboardingDialog(QDialog):
    def __init__(
        self, config: AppConfig, credentials: CredentialStore, storage: Storage, parent=None
    ):
        super().__init__(parent)
        self.config = config
        self.credentials = credentials
        self.storage = storage
        self.setWindowTitle(tr(config.locale, "onboarding.title"))
        self.setModal(True)
        self.locale_combo = QComboBox()
        self.locale_combo.addItems(["en", "de", "ru"])
        self.locale_combo.setCurrentText(config.locale)
        self.audio_combo = QComboBox()
        self._load_audio_devices()
        self.source_combo = QComboBox()
        self.source_combo.addItems(["auto", "ru", "uk", "en", "de"])
        self.source_combo.setCurrentText(config.source_mode)
        self.target_combo = QComboBox()
        self.target_combo.addItems(["de", "en", "ru", "uk"])
        self.target_combo.setCurrentText(config.target_lang)
        self.endpoint_combo = QComboBox()
        self.endpoint_combo.addItems(["global", "eu"])
        self.endpoint_combo.setCurrentText(config.endpoint)
        self.region_edit = QLineEdit(config.azure_region)
        self.region_edit.setPlaceholderText("westus / westeurope / ...")
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText(tr(config.locale, "onboarding.key"))
        self.f0_check = QCheckBox(tr(config.locale, "onboarding.f0"))
        self.f0_check.setChecked(config.f0_acknowledged)
        self.consent_check = QCheckBox(tr(config.locale, "onboarding.consent"))
        self.consent_check.setChecked(config.cloud_consent)
        self.profile_combo = QComboBox()
        self.profile_combo.addItems(["small", "base"])
        self.profile_combo.setCurrentText(config.asr_profile)
        self.threads_spin = QSpinBox()
        self.threads_spin.setRange(1, 8)
        self.threads_spin.setValue(int(config.cpu_threads))
        self.quota_spin = QSpinBox()
        self.quota_spin.setRange(1000, MAX_LOCAL_QUOTA_CHARS)
        self.quota_spin.setSingleStep(10000)
        self.quota_spin.setValue(int(config.quota_cap_chars))
        self.overlay_mode_combo = QComboBox()
        self.overlay_mode_combo.addItems(["target", "original", "bilingual"])
        self.overlay_mode_combo.setCurrentText(str(config.overlay.get("mode", "target")))
        self.font_spin = QSpinBox()
        self.font_spin.setRange(14, 72)
        self.font_spin.setValue(int(config.overlay.get("font_size", 28)))
        self.opacity_spin = QDoubleSpinBox()
        self.opacity_spin.setRange(0.25, 1.0)
        self.opacity_spin.setSingleStep(0.05)
        self.opacity_spin.setValue(float(config.overlay.get("opacity", 0.82)))
        self.monitor_spin = QSpinBox()
        self.monitor_spin.setRange(0, 8)
        self.monitor_spin.setValue(int(config.overlay.get("monitor", 0)))
        self.shortcut_edits = {}
        for action in ["show", "pause", "mode", "previous", "history", "new_session", "export"]:
            self.shortcut_edits[action] = QLineEdit(str(config.shortcuts.get(action, "")))
        self.test_result = QLabel("")
        self.test_result.setWordWrap(True)
        self.test_button = QPushButton(tr(config.locale, "onboarding.test"))
        self.test_button.clicked.connect(self.test_fixed_phrase)

        layout = QVBoxLayout(self)
        intro = QLabel(tr(config.locale, "onboarding.intro"))
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        form.addRow("UI", self.locale_combo)
        form.addRow(tr(config.locale, "onboarding.audio"), self.audio_combo)
        form.addRow(tr(config.locale, "onboarding.source"), self.source_combo)
        form.addRow(tr(config.locale, "onboarding.target"), self.target_combo)
        form.addRow(tr(config.locale, "onboarding.endpoint"), self.endpoint_combo)
        form.addRow(tr(config.locale, "onboarding.region"), self.region_edit)
        form.addRow(tr(config.locale, "onboarding.key"), self.key_edit)
        form.addRow("ASR profile", self.profile_combo)
        form.addRow("CPU threads", self.threads_spin)
        form.addRow("Local quota cap chars", self.quota_spin)
        form.addRow("Overlay mode", self.overlay_mode_combo)
        form.addRow("Overlay font size", self.font_spin)
        form.addRow("Overlay opacity", self.opacity_spin)
        form.addRow("Overlay monitor", self.monitor_spin)
        for action, edit in self.shortcut_edits.items():
            form.addRow(f"Shortcut {action}", edit)
        layout.addLayout(form)
        layout.addWidget(self.f0_check)
        layout.addWidget(self.consent_check)
        layout.addWidget(self.test_button)
        layout.addWidget(self.test_result)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setText(
            tr(config.locale, "onboarding.save")
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(
            tr(config.locale, "onboarding.cancel")
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.resize(680, 620)

    def _load_audio_devices(self) -> None:
        self.audio_combo.addItem("System default", None)
        try:
            for device in WasapiLoopbackSource.list_loopback_devices():
                self.audio_combo.addItem(
                    str(device.get("name", "output")), int(device.get("index"))
                )
        except Exception:
            # Setup remains usable; capture will surface the endpoint error instead
            # of pretending a microphone fallback exists.
            pass

    def _draft_config(self) -> AppConfig:
        cfg = copy.deepcopy(self.config)
        cfg.locale = self.locale_combo.currentText()
        cfg.audio_device_id = self.audio_combo.currentData()
        cfg.source_mode = self.source_combo.currentText()
        cfg.target_lang = self.target_combo.currentText()
        cfg.endpoint = self.endpoint_combo.currentText()
        cfg.azure_region = self.region_edit.text().strip().lower()
        cfg.f0_acknowledged = self.f0_check.isChecked()
        cfg.cloud_consent = self.consent_check.isChecked()
        cfg.setup_complete = True
        cfg.quota_cap_chars = min(self.quota_spin.value(), MAX_LOCAL_QUOTA_CHARS)
        cfg.asr_profile = self.profile_combo.currentText()
        cfg.cpu_threads = self.threads_spin.value()
        cfg.overlay.update(
            {
                "mode": self.overlay_mode_combo.currentText(),
                "font_size": self.font_spin.value(),
                "opacity": self.opacity_spin.value(),
                "monitor": self.monitor_spin.value(),
            }
        )
        for action, edit in self.shortcut_edits.items():
            cfg.shortcuts[action] = edit.text().strip()
        return cfg

    def _entered_or_saved_key(self, profile_id: str) -> str:
        return self.key_edit.text().strip() or (self.credentials.get_key(profile_id) or "")

    def test_fixed_phrase(self) -> None:
        cfg = self._draft_config()
        key = self._entered_or_saved_key(cfg.profile_id)
        if not key or not cfg.f0_acknowledged or not cfg.cloud_consent:
            self.test_result.setText(tr(cfg.locale, "onboarding.invalid"))
            return
        attempt_id = str(uuid.uuid4())
        try:
            QuotaGuard(self.storage, cfg.quota_cap_chars).reserve(
                attempt_id=attempt_id,
                segment_id=None,
                profile_id=cfg.profile_id,
                text=FIXED_TEST_TEXT,
                consent=cfg.can_send_cloud,
            )
        except Exception as exc:
            self.test_result.setText(f"blocked: {exc}")
            return
        client = AzureTranslatorClient(
            AzureRequestContext(endpoint=cfg.endpoint, region=cfg.azure_region, key=key)
        )
        try:
            result = client.translate(
                text=FIXED_TEST_TEXT,
                source_lang="en",
                target_lang=cfg.target_lang,
                attempt_id=attempt_id,
            )
        finally:
            client.close()
        if isinstance(result, TranslationSuccess):
            self.storage.set_quota_outcome(attempt_id, "SUCCESS", "fixed_demo_success")
            self.test_result.setText(f"OK: {result.text}")
        else:
            outcome = (
                "UNCERTAIN" if result.kind.value in {"transient", "invalid_response"} else "FAILED"
            )
            self.storage.set_quota_outcome(attempt_id, outcome, result.safe_code)
            self.test_result.setText(f"blocked: {result.safe_code}")

    def accept(self) -> None:
        cfg = self._draft_config()
        key = self._entered_or_saved_key(cfg.profile_id)
        errors = cfg.validate()
        if not key or not cfg.f0_acknowledged or not cfg.cloud_consent:
            errors.append(tr(cfg.locale, "onboarding.invalid"))
        if errors:
            QMessageBox.warning(self, tr(cfg.locale, "dialog.error"), "\n".join(errors))
            return
        if self.key_edit.text().strip():
            self.credentials.set_key(cfg.profile_id, key)
        self.config = cfg
        super().accept()
