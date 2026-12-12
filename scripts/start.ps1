$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$PythonW = Join-Path $RepoRoot '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $PythonW)) { throw "LinguaLive is not installed. Run scripts\install.ps1 first." }
Start-Process -FilePath $PythonW -ArgumentList '-m lingualive' -WorkingDirectory $RepoRoot
