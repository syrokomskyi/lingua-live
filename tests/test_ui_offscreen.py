from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel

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


def test_tray_tooltip_status_is_localized(tmp_path):
    qapp()
    from lingualive.ui.tray import TrayController

    tray = TrayController("de", {})
    tray.set_status("listening", "on", "ok")
    tooltip = tray.tray.toolTip()
    assert "Aufnahme" in tooltip, f"German UI must not show English status labels: {tooltip!r}"
    assert "capture:" not in tooltip.lower() or "aufnahme" in tooltip.lower()
    tray_en = TrayController("en", {})
    tray_en.set_status("listening", "on", "ok")
    assert "Capture" in tray_en.tray.toolTip()


def test_settings_dialog_title_and_note_are_localized(tmp_path):
    qapp()
    from lingualive.ui.settings import SettingsDialog

    cfg = AppConfig(locale="de")
    dialog = SettingsDialog(cfg, MemoryCredentialStore(), Storage(tmp_path))
    assert dialog.windowTitle() == "Einstellungen", (
        f"settings title must be localized, got {dialog.windowTitle()!r}"
    )
    note_texts = [
        child.text()
        for child in dialog.findChildren(QLabel)
        if hasattr(child, "text") and child.text()
    ]
    assert not any("Changing target language" in text for text in note_texts), (
        "hardcoded English note must not appear in the German settings dialog"
    )
    dialog.storage.close()


def test_overlay_bilingual_original_prefix_is_localized():
    qapp()
    overlay = OverlayWindow(
        {"mode": "bilingual", "x": 0, "y": 0, "width": 300, "height": 100}, locale="de"
    )
    overlay.show_phrase(source="hello", target="hallo")
    text = overlay.label.text()
    assert "[Original]" in text, f"German UI must use the localized prefix: {text!r}"
    assert "[original]" not in text
