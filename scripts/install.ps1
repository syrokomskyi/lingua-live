param(
  [switch]$SkipModels,
  [switch]$NoShortcut
)
$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

function Require-Command($Name, $InstallHint) {
  if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
    throw "$Name is required. $InstallHint"
  }
}

$PythonLauncher = Get-Command py.exe -ErrorAction SilentlyContinue
if ($PythonLauncher) {
  $PythonExe = (& py.exe -3.12 -c "import sys; print(sys.executable)").Trim()
} else {
  $PythonExe = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
}
if (-not (Test-Path $PythonExe)) {
  throw "Python 3.12 x64 is required. Install it user-scope, then rerun this script."
}
Require-Command uv "Install uv user-scope, then rerun this script."

Write-Host "Installing frozen CPU-only Python dependencies..."
& uv sync --frozen --python $PythonExe
if ($LASTEXITCODE -ne 0) { throw "uv sync failed with exit code $LASTEXITCODE" }

$DataDir = Join-Path $env:LOCALAPPDATA 'LinguaLive'
$ModelRoot = Join-Path $DataDir 'models'
New-Item -ItemType Directory -Force -Path $ModelRoot | Out-Null
if (-not $SkipModels) {
  Write-Host "Downloading and verifying pinned local model artifacts (Base, Small, Silero VAD)..."
  & $PythonExe (Join-Path $RepoRoot 'scripts\download_models.py') --manifest (Join-Path $RepoRoot 'models.lock.json') --root $ModelRoot
  if ($LASTEXITCODE -ne 0) { throw "model download/verification failed; existing user data was preserved" }
}

if (-not $NoShortcut) {
  $PythonW = Join-Path $RepoRoot '.venv\Scripts\pythonw.exe'
  if (-not (Test-Path $PythonW)) { throw "missing $PythonW after installation" }
  $shell = New-Object -ComObject WScript.Shell
  $targets = @(
    (Join-Path ([Environment]::GetFolderPath('StartMenu')) 'Programs\LinguaLive.lnk'),
    (Join-Path ([Environment]::GetFolderPath('Desktop')) 'LinguaLive.lnk')
  )
  foreach ($linkPath in $targets) {
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $linkPath) | Out-Null
    # WScript.Shell.Save() converts the destination path through the system ANSI
    # codepage, so saving directly into a folder whose name the codepage cannot
    # represent (e.g. a Cyrillic OneDrive-redirected Desktop) fails with
    # FileNotFoundException. Save into an ASCII temp path first, then move the
    # finished .lnk — its content does not depend on where the file itself sits.
    $tempLink = Join-Path $env:TEMP ('LinguaLive-' + [Guid]::NewGuid().ToString('N') + '.lnk')
    $shortcut = $shell.CreateShortcut($tempLink)
    $shortcut.TargetPath = $PythonW
    $shortcut.Arguments = '-m lingualive'
    $shortcut.WorkingDirectory = $RepoRoot
    $shortcut.Description = 'LinguaLive local live translation'
    $shortcut.Save()
    Move-Item -LiteralPath $tempLink -Destination $linkPath -Force
  }
  Write-Host "Shortcuts created without console window."
}
Write-Host "LinguaLive installation completed. User data remains in $DataDir."
