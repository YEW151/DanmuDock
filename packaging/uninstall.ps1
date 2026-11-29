param(
  [switch]$Purge,
  [switch]$Force
)
$ErrorActionPreference = "Stop"

function Write-JsonNoBom([string]$Path, $Object) {
  $text = $Object | ConvertTo-Json -Depth 20
  [IO.File]::WriteAllText($Path, $text, (New-Object System.Text.UTF8Encoding($false)))
}

$macast = Join-Path $env:LOCALAPPDATA "xfangfang\Macast"
$helperDst = Join-Path $macast "helper"
$exe = Join-Path $helperDst "DanmuDock.exe"
$running = @(Get-Process -Name "DanmuDock" -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe })
if ($running.Count -gt 0) {
  if (-not $Force) {
    throw "DanmuDock 正在运行，请先从托盘退出；或加 -Force 强制结束。"
  }
  $running | Stop-Process -Force
}

$settingFile = Join-Path $macast "macast_setting.json"
$stateFile = Join-Path $macast "danmudock-install.json"
$target = "PotPlayer Renderer"
if (Test-Path $stateFile) {
  try {
    $info = Get-Content $stateFile -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($info.previous_renderer) { $target = $info.previous_renderer }
    if ($target -eq "BiliDanmaku PotPlayer" -or $target -eq "DanmuDock") { $target = "PotPlayer Renderer" }
  } catch { }
}
if (Test-Path $settingFile) {
  try {
    $json = Get-Content $settingFile -Raw -Encoding UTF8 | ConvertFrom-Json
    $json | Add-Member -NotePropertyName Macast_Renderer -NotePropertyValue $target -Force
    Write-JsonNoBom $settingFile $json
  } catch {
    Write-Warning "恢复 macast_setting.json 失败：$_"
  }
}

$renderer = Join-Path $macast "renderer\bili_danmaku.py"
if (Test-Path $renderer) { Remove-Item $renderer -Force }
if (Test-Path $helperDst) { Remove-Item $helperDst -Recurse -Force }
if (Test-Path $stateFile) { Remove-Item $stateFile -Force }
$lnkPath = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\DanmuDock.lnk"
if (Test-Path $lnkPath) { Remove-Item $lnkPath -Force }
$desktopLnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "DanmuDock.lnk"
if (Test-Path $desktopLnk) { Remove-Item $desktopLnk -Force }
$unlnkPath = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\卸载 DanmuDock.lnk"
if (Test-Path $unlnkPath) { Remove-Item $unlnkPath -Force }
Remove-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "DanmuDock" -ErrorAction SilentlyContinue
if ($Purge) {
  $cfg = Join-Path $env:LOCALAPPDATA "DanmuDock"
  if (Test-Path $cfg) { Remove-Item $cfg -Recurse -Force }
  Write-Host "已删除配置与缓存：$cfg"
}

Write-Host "已卸载 DanmuDock。"
Write-Host "渲染器已恢复为：$target（重启 Macast 生效）。"
