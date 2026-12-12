from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from lingualive.config import AppConfig
from lingualive.credentials import MemoryCredentialStore
from lingualive.localization import tr
from lingualive.storage import Storage
from lingualive.ui.hotkeys import parse_shortcut
from lingualive.ui.onboarding import OnboardingDialog
from lingualive.ui.overlay import OverlayWindow


def qapp():
    return QApplication.instance() or QApplication([])


def test_overlay_modes_and_click_through():
    qapp()
    overlay = OverlayWindow({"mode": "target", "x": 0, "y": 0, "width": 300, "height": 100})
    overlay.show_phrase(source="hello", target="hallo")
    assert overlay.label.text() == "hallo"
    overlay.set_mode("original")
    assert overlay.label.text() == "hello"
    overlay.set_mode("bilingual")
    assert "hallo" in overlay.label.text() and "hello" in overlay.label.text()
    assert overlay.cycle_mode() == "target"
    overlay.set_click_through(False)
    assert overlay.edit_mode
    overlay.set_click_through(True)
    assert not overlay.edit_mode


def test_onboarding_requires_explicit_f0_key_and_consent(tmp_path):
    qapp()
    cfg = AppConfig()
    dialog = OnboardingDialog(cfg, MemoryCredentialStore(), Storage(tmp_path))
    dialog.region_edit.setText("westus")
    dialog.key_edit.setText("test-key")
    draft = dialog._draft_config()
    assert not draft.f0_acknowledged
    assert not draft.cloud_consent
    dialog.f0_check.setChecked(True)
    dialog.consent_check.setChecked(True)
    draft = dialog._draft_config()
    assert draft.can_send_cloud
    assert draft.azure_region == "westus"
    dialog.storage.close()


def test_localization_fallback_and_hotkey_parse():
    assert tr("ru", "tray.exit") == "Выход"
    assert tr("de", "missing.key") == "missing.key"
    assert parse_shortcut("Ctrl+Alt+X") is not None
    _modifiers, vk = parse_shortcut("Ctrl+Alt+X")
    assert vk == ord("X")
    assert parse_shortcut("X") is None


def test_stale_completion_policy_filters_old_segments_from_automatic_overlay():
    from lingualive.app import should_auto_show_completion

    assert should_auto_show_completion(
        segment_session_id="live",
        active_session_id="live",
        segment_end_ms=9_000,
        latest_capture_end_ms=10_000,
    )
    assert not should_auto_show_completion(
        segment_session_id="live",
        active_session_id="live",
        segment_end_ms=1_000,
        latest_capture_end_ms=10_000,
    )
    assert not should_auto_show_completion(
        segment_session_id="old",
        active_session_id="live",
        segment_end_ms=9_000,
        latest_capture_end_ms=10_000,
    )
    assert not should_auto_show_completion(
        segment_session_id="live",
        active_session_id=None,
        segment_end_ms=9_000,
        latest_capture_end_ms=10_000,
    )
