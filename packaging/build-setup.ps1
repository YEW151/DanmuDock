param([string]$Python = "python")
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Libs = Join-Path $Root ".build-libs"
if (Test-Path $Libs) { $env:PYTHONPATH = "$Libs;$Root" } else { $env:PYTHONPATH = $Root }

$m = Select-String -Path (Join-Path $Root "helper\__init__.py") -Pattern '__version__ = "([0-9.]+)"'
if (-not $m) { throw "cannot read version from helper/__init__.py" }
$Version = $m.Matches[0].Groups[1].Value
$zip = Join-Path $Root "release\DanmuDock-$Version-win64.zip"
if (-not (Test-Path $zip)) { throw "missing $zip; run packaging/package.ps1 first" }

$name = "DanmuDock-$Version-setup"
Push-Location $Root
try {
  & $Python -m PyInstaller --noconfirm --clean --onefile --windowed `
    --name $name `
    --icon (Join-Path $Root "assets\icon.ico") `
    --version-file (Join-Path $Root "packaging\setup_version_info.txt") `
    --add-data "$zip;." `
    --paths $Root `
    --distpath (Join-Path $Root "dist-setup") `
    --workpath (Join-Path $Root "build-setup") `
    (Join-Path $Root "packaging\setup_app.py")
  if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed: $LASTEXITCODE" }
  $exe = Join-Path $Root "dist-setup\$name.exe"
  if (-not (Test-Path $exe)) { throw "missing output: $exe" }
  Copy-Item $exe (Join-Path $Root "release\$name.exe") -Force
  Write-Host "OK $exe"
} finally {
  Pop-Location
}
