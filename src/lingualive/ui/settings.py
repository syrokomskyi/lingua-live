"""Settings dialog built on the same explicit consent model as onboarding."""

from __future__ import annotations

from PySide6.QtWidgets import QLabel

from lingualive.config import AppConfig
from lingualive.credentials import CredentialStore
from lingualive.storage import Storage
from lingualive.ui.onboarding import OnboardingDialog


class SettingsDialog(OnboardingDialog):
    def __init__(
        self, config: AppConfig, credentials: CredentialStore, storage: Storage, parent=None
    ):
        super().__init__(config, credentials, storage, parent)
        self.setWindowTitle("LinguaLive settings")
        note = QLabel(
            "Changing target language applies to the next new session. Cloud consent can be revoked here at any time."
        )
        note.setWordWrap(True)
        self.layout().insertWidget(1, note)
