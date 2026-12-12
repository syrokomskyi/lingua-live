"""Simple JSON UI string catalog with English fallback."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

SUPPORTED_UI_LOCALES = ("en", "de", "ru")


@lru_cache(maxsize=8)
def _load(locale: str) -> dict[str, str]:
    path = Path(__file__).parent / "locales" / f"{locale}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def tr(locale: str, key: str, **kwargs) -> str:
    text = _load(locale).get(key) or _load("en").get(key) or key
    if kwargs:
        try:
            return text.format(**kwargs)
        except Exception:
            return text
    return text
