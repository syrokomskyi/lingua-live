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


def test_overlay_modes_rebuild_rows():
    qapp()
    overlay = OverlayWindow({"mode": "target"})
    overlay.show_phrase(source="hello", target="hallo")
    assert overlay.rows_text() == ["hallo"]
    overlay.set_mode("original")
    assert overlay.rows_text() == ["hello"]
    overlay.set_mode("bilingual")
    assert overlay.rows_text() == ["hallo | hello"]
    assert overlay.cycle_mode() == "target"


def test_overlay_bilingual_columns_translation_left_original_right():
    qapp()
    overlay = OverlayWindow({"mode": "bilingual"})
    overlay.show_phrase(source="hello", target="hallo")
    row = overlay._row_widgets[0]
    labels = row.findChildren(QLabel)
    assert len(labels) == 2
    assert labels[0].text() == "hallo"
    assert labels[1].text() == "hello"


def test_overlay_feed_accumulates_and_trims_oldest():
    qapp()
    overlay = OverlayWindow({"mode": "target", "font_size": 28})
    for index in range(200):
        overlay.show_phrase(source=f"line {index}", target=f"zeile {index}")
    rows = overlay.rows_text()
    assert 1 < len(rows) < 200
    assert rows[-1] == "zeile 199"
    last = overlay._row_widgets[-1]
    assert last.geometry().bottom() <= overlay.height() - 10
    assert last.geometry().bottom() >= overlay.height() - 100
    first = overlay._row_widgets[0]
    assert first.geometry().top() >= 0


def test_overlay_geometry_half_screen_full_width_and_placement_cycle():
    qapp()
    overlay = OverlayWindow({"mode": "target", "placement": "bottom"})
    geo = overlay._screen_geometry()
    assert overlay.width() == geo.width()
    assert overlay.height() == geo.height() // 2
    assert overlay.y() + overlay.height() == geo.y() + geo.height()
    assert overlay.cycle_placement() == "top"
    assert overlay.y() == geo.y()
    assert overlay.cycle_placement() == "bottom"
    assert overlay.y() + overlay.height() == geo.y() + geo.height()


def test_overlay_row_labels_left_aligned():
    qapp()
    overlay = OverlayWindow({"mode": "target"})
    overlay.show_phrase(source="hello", target="hallo")
    row = overlay._row_widgets[0]
    label = row.findChildren(QLabel)[0]
    assert label.alignment() & Qt.AlignmentFlag.AlignLeft


def test_clear_text_empties_feed():
    qapp()
    overlay = OverlayWindow({"mode": "target"})
    overlay.show_phrase(source="hello", target="hallo")
    overlay.clear_text()
    assert overlay.rows_text() == []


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


def test_overlay_font_change_rebuilds_rows_without_losing_text():
    qapp()
    overlay = OverlayWindow({"mode": "target", "font_size": 20})
    overlay.show_phrase(source="hello", target="hallo welt")
    overlay.apply_display_config({"mode": "target", "font_size": 48})
    assert overlay.rows_text() == ["hallo welt"]
    label = overlay._row_widgets[0].findChildren(QLabel)[0]
    assert "font-size: 48px" in label.styleSheet()


def test_overlay_guarantees_at_least_five_rows_at_large_fonts():
    qapp()
    overlay = OverlayWindow({"mode": "target", "font_size": 72})
    for index in range(30):
        overlay.show_phrase(source=f"line {index}", target=f"zeile {index}")
    assert len(overlay.rows_text()) >= 5
    last = overlay._row_widgets[-1]
    assert last.geometry().bottom() <= overlay.height() - 20
