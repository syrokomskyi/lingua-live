"""Validated local configuration for LinguaLive.

Configuration is deliberately non-secret. The Azure key lives only in the
platform credential store and is never copied into this file.
"""

from __future__ import annotations

import contextlib
import json
import locale
import os
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .contracts import DEFAULT_TARGET_LANGUAGE, SUPPORTED_LANGUAGES, TARGET_LANGUAGES

CONFIG_SCHEMA_VERSION = 1
MAX_LOCAL_QUOTA_CHARS = 1_800_000
DEFAULT_LOCAL_QUOTA_CHARS = 1_800_000
ENDPOINTS = frozenset({"global", "eu"})
EU_COMPATIBLE_REGIONS = frozenset(
    {"westeurope", "northeurope", "francecentral", "germanywestcentral"}
)
REGION_MIN_LEN = 2
REGION_MAX_LEN = 40


def default_data_dir() -> Path:
    override = os.environ.get("LINGUALIVE_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    root = os.environ.get("LOCALAPPDATA")
    if root:
        return Path(root) / "LinguaLive"
    return Path.home() / ".local" / "share" / "LinguaLive"


def default_ui_locale() -> str:
    lang = (locale.getlocale()[0] or "en").split("_")[0].lower()
    return lang if lang in {"en", "de", "ru"} else "en"


def os_replace_with_retry(
    source: str, target: Path, *, attempts: int = 5, delay_seconds: float = 0.2
) -> None:
    for attempt in range(attempts):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(delay_seconds)


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os_replace_with_retry(temp_name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp_name)
        raise


@dataclass(slots=True)
class AppConfig:
    schema_version: int = CONFIG_SCHEMA_VERSION
    locale: str = field(default_factory=default_ui_locale)
    audio_device_id: str | None = None
    source_mode: str = "auto"
    target_lang: str = DEFAULT_TARGET_LANGUAGE
    endpoint: str = "global"
    azure_region: str = ""
    profile_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    f0_acknowledged: bool = False
    cloud_consent: bool = False
    setup_complete: bool = False
    quota_cap_chars: int = DEFAULT_LOCAL_QUOTA_CHARS
    overlay: dict[str, Any] = field(
        default_factory=lambda: {
            "height": 130,
            "opacity": 0.82,
            "font_size": 28,
            "mode": "target",
            "monitor": 0,
            "placement": "bottom",
            "hide_after_seconds": 6,
        }
    )
    shortcuts: dict[str, str] = field(
        default_factory=lambda: {
            "show": "Ctrl+Alt+L",
            "pause": "Ctrl+Alt+P",
            "mode": "Ctrl+Alt+B",
            "previous": "Ctrl+Alt+R",
            "history": "Ctrl+Alt+H",
            "new_session": "Ctrl+Alt+N",
            "export": "Ctrl+Alt+E",
        }
    )
    retention: dict[str, Any] = field(default_factory=lambda: {"keep_sessions": True})
    asr_profile: str = "small"
    cpu_threads: int = 4

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.schema_version != CONFIG_SCHEMA_VERSION:
            errors.append("unsupported config schema version")
        if self.locale not in {"en", "de", "ru"}:
            errors.append("locale must be en, de, or ru")
        if self.source_mode != "auto" and self.source_mode not in SUPPORTED_LANGUAGES:
            errors.append("source_mode must be auto or one of ru/uk/en/de")
        if self.target_lang not in TARGET_LANGUAGES:
            errors.append("target_lang must be one of de/en/ru/uk")
        if self.endpoint not in ENDPOINTS:
            errors.append("endpoint must be global or eu")
        normalized_region = self.azure_region.strip().lower()
        if self.setup_complete:
            if not normalized_region or not normalized_region.isalnum():
                errors.append("azure_region is required and must contain only letters/digits")
            if len(normalized_region) < REGION_MIN_LEN or len(normalized_region) > REGION_MAX_LEN:
                errors.append("azure_region length is invalid")
            if self.endpoint == "eu" and normalized_region not in EU_COMPATIBLE_REGIONS:
                errors.append("eu endpoint requires a compatible EU Azure region")
        if not isinstance(self.f0_acknowledged, bool) or not isinstance(self.cloud_consent, bool):
            errors.append("acknowledgement and consent must be booleans")
        if (
            not isinstance(self.quota_cap_chars, int)
            or not 0 < self.quota_cap_chars <= MAX_LOCAL_QUOTA_CHARS
        ):
            errors.append("quota cap must be positive and not above 1,800,000 characters")
        if self.asr_profile not in {"base", "small"}:
            errors.append("asr_profile must be base or small")
        if not 1 <= int(self.cpu_threads) <= 8:
            errors.append("cpu_threads must be between 1 and 8")
        if str(self.overlay.get("mode", "target")) not in {"target", "original", "bilingual"}:
            errors.append("overlay mode must be target/original/bilingual")
        try:
            if not 14 <= int(self.overlay.get("font_size", 28)) <= 72:
                errors.append("overlay font size must be 14..72")
            if not 0.25 <= float(self.overlay.get("opacity", 0.82)) <= 1.0:
                errors.append("overlay opacity must be 0.25..1.0")
        except (TypeError, ValueError):
            errors.append("overlay font size/opacity must be numeric")
        for action, shortcut in self.shortcuts.items():
            if not shortcut:
                continue
            parts = [part.strip().lower() for part in str(shortcut).split("+") if part.strip()]
            key = parts[-1] if parts else ""
            if (
                len(parts) < 2
                or len(key) != 1
                or not key.isalnum()
                or not ({"ctrl", "alt"} & set(parts[:-1]))
            ):
                errors.append(f"shortcut {action} must use Ctrl/Alt plus one letter or digit")
        return errors

    @property
    def can_send_cloud(self) -> bool:
        return bool(self.setup_complete and self.f0_acknowledged and self.cloud_consent)


class ConfigStore:
    def __init__(self, data_dir: Path | None = None):
        self.data_dir = (data_dir or default_data_dir()).resolve()
        self.path = self.data_dir / "config.json"

    def load(self) -> AppConfig:
        if not self.path.exists():
            return AppConfig()
        with self.path.open("r", encoding="utf-8") as fh:
            raw = json.load(fh)
        if not isinstance(raw, dict):
            raise ValueError("config root must be an object")
        allowed = set(AppConfig.__dataclass_fields__)
        filtered = {k: v for k, v in raw.items() if k in allowed}
        cfg = AppConfig(**filtered)
        errors = cfg.validate()
        if errors:
            raise ValueError("invalid config: " + "; ".join(errors))
        return cfg

    def save(self, cfg: AppConfig) -> None:
        errors = cfg.validate()
        if errors:
            raise ValueError("invalid config: " + "; ".join(errors))
        atomic_write_json(self.path, asdict(cfg))
