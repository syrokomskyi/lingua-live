param(
  [string]$ModelRoot = (Join-Path $env:LOCALAPPDATA 'LinguaLive\models'),
  [string[]]$Artifact
)
$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$PythonExe = Join-Path $RepoRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $PythonExe)) { $PythonExe = 'py.exe' }
$argsList = @((Join-Path $RepoRoot 'scripts\download_models.py'), '--manifest', (Join-Path $RepoRoot 'models.lock.json'), '--root', $ModelRoot)
foreach ($item in $Artifact) { $argsList += @('--artifact', $item) }
if ($PythonExe -eq 'py.exe') { & py.exe -3.12 @argsList } else { & $PythonExe @argsList }
exit $LASTEXITCODE
