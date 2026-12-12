"""Install/start script validation.

G01 depends on PowerShell scripts that nothing else exercises before a
clean-machine install. Parsing them with the real PowerShell parser at
least proves they are syntactically valid and free of parse-time errors;
it does not prove runtime behavior on a clean machine.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = sorted((REPO / "scripts").glob("*.ps1"))


def powershell_parse_errors() -> dict[str, list[str]]:
    ps_script = """
$results = @()
foreach ($f in @(%FILES%)) {
  $errors = $null
  [void][System.Management.Automation.Language.Parser]::ParseFile($f, [ref]$null, [ref]$errors)
  $results += [pscustomobject]@{
    file = $f
    errors = @($errors | ForEach-Object { $_.Message })
  }
}
$results | ConvertTo-Json -Compress
"""
    files = ",".join(f"'{str(path).replace(chr(92), chr(92) * 2)}'" for path in SCRIPTS)
    ps_script = ps_script.replace("%FILES%", files)
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, f"powershell parser invocation failed: {proc.stderr[:400]}"
    raw = proc.stdout.strip()
    data = json.loads(raw) if raw else []
    if isinstance(data, dict):
        data = [data]
    return {Path(item["file"]).name: item["errors"] for item in data}


def test_powershell_scripts_have_no_parse_errors():
    assert len(SCRIPTS) >= 3, "install.ps1, start.ps1 and download-models.ps1 must exist"
    parsed = powershell_parse_errors()
    failures = {name: errs for name, errs in parsed.items() if errs}
    assert not failures, f"PowerShell parse errors: {failures}"


def test_install_script_uses_frozen_reproducible_install():
    text = (REPO / "scripts" / "install.ps1").read_text(encoding="utf-8")
    assert "--frozen" in text, "install must use the frozen lockfile for reproducibility"
    assert "uv sync" in text, "install must install dependencies through uv"


def test_start_script_launches_without_console_window():
    text = (REPO / "scripts" / "start.ps1").read_text(encoding="utf-8")
    assert "pythonw" in text.lower() or "WindowStyle" in text or "-WindowStyle" in text, (
        "start.ps1 must launch the GUI without a console window"
    )
