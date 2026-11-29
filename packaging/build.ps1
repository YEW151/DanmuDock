param(
  [string]$Python = "python",
  [string]$Libs = "",
  [switch]$Clean
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
if (-not $Libs) { $Libs = Join-Path $Root ".build-libs" }
if (Test-Path $Libs) { $env:PYTHONPATH = "$Libs;$Root" } else { $env:PYTHONPATH = $Root }
$pyArgs = @("-m", "PyInstaller", "--noconfirm")
if ($Clean) { $pyArgs += "--clean" }
$pyArgs += @(
  "--distpath", (Join-Path $Root "dist"),
  "--workpath", (Join-Path $Root "build"),
  (Join-Path $Root "packaging\DanmuDock.spec")
)
Push-Location $Root
try {
  & $Python @pyArgs
  if ($LASTEXITCODE -ne 0) { throw "PyInstaller 退出码 $LASTEXITCODE" }
  $exe = Join-Path $Root "dist\DanmuDock\DanmuDock.exe"
  if (-not (Test-Path $exe)) { throw "构建产物不存在：$exe" }
  Write-Host "OK $exe"
} finally {
  Pop-Location
}
