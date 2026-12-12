from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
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


def test_overlay_modes():
    qapp()
    overlay = OverlayWindow({"mode": "target", "height": 100})
    overlay.show_phrase(source="hello", target="hallo")
    assert overlay.label.text() == "hallo"
    overlay.set_mode("original")
    assert overlay.label.text() == "hello"
    overlay.set_mode("bilingual")
    assert "hallo" in overlay.label.text() and "hello" in overlay.label.text()
    assert overlay.cycle_mode() == "target"


def test_overlay_full_width_left_aligned_and_placement_cycle():
    qapp()
    overlay = OverlayWindow({"mode": "target", "height": 100, "placement": "bottom"})
    geo = overlay._screen_geometry()
    assert overlay.width() == geo.width()
    assert overlay.label.alignment() & Qt.AlignmentFlag.AlignLeft
    bottom_y = geo.y() + geo.height() - overlay.height()
    assert overlay.y() == bottom_y
    assert overlay.cycle_placement() == "top"
    assert overlay.y() == geo.y()
    assert overlay.cycle_placement() == "bottom"
    assert overlay.y() == bottom_y


def test_overlay_bottom_placement_grows_upward():
    qapp()
    overlay = OverlayWindow({"mode": "target", "height": 100, "font_size": 20})
    geo = overlay._screen_geometry()
    y_before = overlay.y()
    overlay.apply_display_config({"mode": "target", "font_size": 60, "height": 100})
    overlay.show_phrase(
        source="hello",
        target="ein ziemlich langer deutscher satz der umbrochen werden muss",
    )
    if overlay.height() > 100:
        assert overlay.y() < y_before
        assert overlay.y() + overlay.height() == geo.y() + geo.height()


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


def test_overlay_bilingual_separates_lines_with_blank_gap_without_label():
    qapp()
    overlay = OverlayWindow({"mode": "bilingual", "height": 100}, locale="de")
    overlay.show_phrase(source="hello", target="hallo")
    text = overlay.label.text()
    assert text == "hallo\n\nhello"
    overlay.show_phrase(source="hello", target=None)
    assert overlay.label.text() == "hello"


def test_translation_factory_reads_live_config_after_settings_replacement():
    """Regression: settings replace the AppConfig object instead of mutating it.
    A factory closing over the original object keeps serving the pre-settings
    region/endpoint forever — proven in live acceptance when the fixed-phrase
    test passed but the running pipeline kept failing auth with the stale
    region."""
    from lingualive.app import build_translation_factory
    from lingualive.config import AppConfig
    from lingualive.credentials import MemoryCredentialStore

    credentials = MemoryCredentialStore()
    initial = AppConfig(azure_region="centralus", endpoint="global", setup_complete=True)
    credentials.set_key(initial.profile_id, "key-never-logged")
    holder = {"config": initial}
    factory = build_translation_factory(lambda: holder["config"], credentials)

    first = factory()
    assert first is not None
    assert first.context.region == "centralus"

    # settings acceptance replaces the object, exactly like dialog.config does
    updated = AppConfig(
        azure_region="germanywestcentral",
        endpoint="global",
        setup_complete=True,
        profile_id=initial.profile_id,
    )
    holder["config"] = updated

    rebuilt = factory()
    assert rebuilt is not None
    assert rebuilt.context.region == "germanywestcentral"


def test_wasapi_factory_reads_live_audio_device_selection():
    """Same live-config indirection for the capture device: a device picked in
    settings must reach the next capture start, not the startup snapshot."""
    from lingualive.app import wasapi_factory
    from lingualive.config import AppConfig

    initial = AppConfig(setup_complete=True)
    holder = {"config": initial}
    factory = wasapi_factory(lambda: holder["config"])
    source = factory()
    assert source.device_index is None

    updated = AppConfig(setup_complete=True, audio_device_id="3")
    holder["config"] = updated
    source = factory()
    assert source.device_index == 3


def test_overlay_height_grows_to_fit_large_font():
    qapp()
    overlay = OverlayWindow({"mode": "target", "height": 100, "font_size": 20})
    overlay.apply_display_config({"mode": "target", "font_size": 48, "height": 100})
    long_text = "ein ziemlich langer deutscher satz der umbrochen werden muss " * 12
    overlay.show_phrase(source="hello", target=long_text)
    assert overlay.height() > 100
