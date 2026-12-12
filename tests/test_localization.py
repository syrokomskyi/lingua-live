"""Localization catalog consistency.

Missing keys degrade silently to raw key names or English fallback, and
mismatched format placeholders produce unformatted strings at runtime.
Neither is acceptable in a release candidate without an automated guard.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LOCALE_DIR = REPO / "src" / "lingualive" / "locales"
SRC = REPO / "src" / "lingualive"
TR_CALL = re.compile(r"""\btr\(\s*[^,]+,\s*["']([a-z0-9_.]+)["']""")
PLACEHOLDER = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


def catalogs() -> dict[str, dict[str, str]]:
    result = {}
    for path in sorted(LOCALE_DIR.glob("*.json")):
        result[path.stem] = json.loads(path.read_text(encoding="utf-8"))
    return result


def test_locale_key_sets_are_identical_and_non_empty():
    cats = catalogs()
    assert set(cats) == {"en", "de", "ru"}, f"unexpected locale set: {sorted(cats)}"
    reference = set(cats["en"])
    assert len(reference) >= 30, "English catalog should contain the full UI string set"
    problems = []
    for locale in ("de", "ru"):
        missing = sorted(reference - set(cats[locale]))
        extra = sorted(set(cats[locale]) - reference)
        if missing:
            problems.append(f"{locale} missing: {missing}")
        if extra:
            problems.append(f"{locale} extra: {extra}")
        empty = sorted(key for key, value in cats[locale].items() if not value.strip())
        if empty:
            problems.append(f"{locale} empty values: {empty}")
    assert not problems, "; ".join(problems)


def keys_used_in_code(cats: dict[str, dict[str, str]]) -> dict[str, list[str]]:
    """Extract catalog-key literals, including keys passed indirectly (tray menu tuples)."""
    namespaces = sorted({key.split(".", 1)[0] for key in cats["en"]})
    joined = "|".join(namespaces)
    pattern = re.compile(rf"""["']((?:{joined})\.[a-z0-9_]+(?:\.[a-z0-9_]+)*)["']""")
    used: dict[str, list[str]] = {}
    file_extensions = {"json", "sqlite3", "lock", "txt", "log", "wav", "ps1", "md", "html"}
    for path in sorted(SRC.rglob("*.py")):
        for match in pattern.finditer(path.read_text(encoding="utf-8")):
            key = match.group(1)
            if key.rsplit(".", 1)[-1] in file_extensions:
                continue  # filenames like status.json or history.sqlite3 are not catalog keys
            used.setdefault(key, []).append(path.name)
    return used


def test_every_key_used_in_code_exists_in_all_locales():
    cats = catalogs()
    used = keys_used_in_code(cats)
    assert len(used) >= 30, f"key extraction found too few keys: {len(used)}"
    missing = []
    for key in sorted(used):
        for locale, catalog in cats.items():
            if key not in catalog:
                missing.append(f"{key} (used in {sorted(set(used[key]))[0]}) absent in {locale}")
    assert not missing, f"keys missing from catalogs: {missing}"


def test_no_dead_catalog_keys():
    """Every catalog key must be referenced in code; dead keys hide unfinished wiring."""
    cats = catalogs()
    used = keys_used_in_code(cats)
    dead = sorted(set(cats["en"]) - set(used))
    assert not dead, f"catalog keys never referenced in code: {dead}"


def test_format_placeholders_match_across_locales():
    cats = catalogs()
    mismatched = []
    for key, en_value in cats["en"].items():
        en_ph = set(PLACEHOLDER.findall(en_value))
        for locale in ("de", "ru"):
            value = cats[locale].get(key)
            if value is None:
                continue
            if set(PLACEHOLDER.findall(value)) != en_ph:
                mismatched.append(
                    f"{key}: en{sorted(en_ph)} != {locale}{sorted(set(PLACEHOLDER.findall(value)))}"
                )
    assert not mismatched, f"placeholder mismatches: {mismatched}"
