param([string]$Version = "")
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
if (-not $Version) {
  $m = Select-String -Path (Join-Path $Root "helper\__init__.py") -Pattern '__version__ = "([0-9.]+)"'
  if ($m) { $Version = $m.Matches[0].Groups[1].Value }
}
if (-not $Version) { throw "无法读取版本号" }

$dist = Join-Path $Root "dist\DanmuDock"
if (-not (Test-Path (Join-Path $dist "DanmuDock.exe"))) {
  throw "未找到构建产物，请先运行 packaging/build.ps1"
}
$release = Join-Path $Root "release"
$name = "DanmuDock-$Version"
$out = Join-Path $release $name
if (Test-Path $out) { Remove-Item $out -Recurse -Force }
New-Item -ItemType Directory -Force -Path (Join-Path $out "helper"), (Join-Path $out "renderer") | Out-Null
Copy-Item (Join-Path $dist "*") (Join-Path $out "helper") -Recurse -Force
Copy-Item (Join-Path $Root "macast_plugin\renderer\bili_danmaku.py") (Join-Path $out "renderer") -Force
foreach ($f in @("install.ps1", "install.bat", "uninstall.ps1", "uninstall.bat")) {
  Copy-Item (Join-Path $Root "packaging\$f") $out -Force
}
foreach ($f in @("README.md", "LICENSE", "CHANGELOG.md", "AUTHORS", "THIRD_PARTY.md")) {
  $p = Join-Path $Root $f
  if (Test-Path $p) { Copy-Item $p $out -Force }
}
$licenses = Join-Path $Root "licenses"
if (Test-Path $licenses) { Copy-Item $licenses $out -Recurse -Force }
$docsOut = Join-Path $out "docs"
New-Item -ItemType Directory -Force -Path $docsOut | Out-Null
foreach ($f in @("guide.md", "faq.md", "install.md")) {
  $p = Join-Path $Root "docs\$f"
  if (Test-Path $p) { Copy-Item $p $docsOut -Force }
}
foreach ($f in @("SECURITY.md", "CONTRIBUTING.md")) {
  $p = Join-Path $Root $f
  if (Test-Path $p) { Copy-Item $p $out -Force }
}
$zip = Join-Path $release "$name-win64.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }
Compress-Archive -Path (Join-Path $out "*") -DestinationPath $zip -CompressionLevel Optimal
Write-Host "OK $zip"
