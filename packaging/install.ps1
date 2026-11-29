param(
  [switch]$NoRendererSwitch,
  [switch]$NoShortcut,
  [string]$PackageRoot = $PSScriptRoot
)
$ErrorActionPreference = "Stop"

function Write-JsonNoBom([string]$Path, $Object) {
  $text = $Object | ConvertTo-Json -Depth 20
  [IO.File]::WriteAllText($Path, $text, (New-Object System.Text.UTF8Encoding($false)))
}

$macast = Join-Path $env:LOCALAPPDATA "xfangfang\Macast"
if (-not (Test-Path $macast)) {
  throw "找不到 Macast 目录：$macast。请先启动一次 Macast，再运行安装。"
}
$helperSrc = Join-Path $PackageRoot "helper"
$rendererSrc = Join-Path $PackageRoot "renderer\bili_danmaku.py"
if (-not (Test-Path (Join-Path $helperSrc "DanmuDock.exe"))) {
  throw "安装包不完整：缺少 helper\DanmuDock.exe"
}
if (-not (Test-Path $rendererSrc)) {
  throw "安装包不完整：缺少 renderer\bili_danmaku.py"
}

$running = @(Get-Process -Name "DanmuDock" -ErrorAction SilentlyContinue)
if ($running.Count -gt 0) {
  throw "DanmuDock 正在运行，请先从托盘退出，再重新安装。"
}

$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$helperDst = Join-Path $macast "helper"
$rendererDst = Join-Path $macast "renderer"
New-Item -ItemType Directory -Force -Path $rendererDst | Out-Null
if (Test-Path $helperDst) {
  Copy-Item $helperDst "$helperDst.bak-$stamp" -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $helperDst | Out-Null
Copy-Item (Join-Path $helperSrc "*") $helperDst -Recurse -Force
Copy-Item $rendererSrc (Join-Path $rendererDst "bili_danmaku.py") -Force

$dataDir = Join-Path $env:LOCALAPPDATA "DanmuDock"
New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
foreach ($name in @("uninstall.bat", "uninstall.ps1")) {
  $src = Join-Path $PackageRoot $name
  if (Test-Path $src) { Copy-Item $src $dataDir -Force }
}

$settingFile = Join-Path $macast "macast_setting.json"
$stateFile = Join-Path $macast "danmudock-install.json"
$prev = $null
if (Test-Path $settingFile) {
  Copy-Item $settingFile "$settingFile.bak-$stamp" -Force
  try {
    $json = Get-Content $settingFile -Raw -Encoding UTF8 | ConvertFrom-Json
    $prev = $json.Macast_Renderer
    if (-not $NoRendererSwitch) {
      $json | Add-Member -NotePropertyName Macast_Renderer -NotePropertyValue "DanmuDock" -Force
      Write-JsonNoBom $settingFile $json
    }
  } catch {
    Write-Warning "修改 macast_setting.json 失败：$_"
  }
}
Write-JsonNoBom $stateFile ([ordered]@{
  previous_renderer = $prev
  installed_at = (Get-Date).ToString("s")
})

$exe = Join-Path $helperDst "DanmuDock.exe"
if (-not $NoShortcut) {
  $lnkPath = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\DanmuDock.lnk"
  $ws = New-Object -ComObject WScript.Shell
  $lnk = $ws.CreateShortcut($lnkPath)
  $lnk.TargetPath = $exe
  $lnk.Arguments = "--show"
  $lnk.IconLocation = "$exe,0"
  $lnk.WorkingDirectory = $helperDst
  $lnk.Save()

  $desktop = [Environment]::GetFolderPath("Desktop")
  if ($desktop -and (Test-Path $desktop)) {
    $dlnk = $ws.CreateShortcut((Join-Path $desktop "DanmuDock.lnk"))
    $dlnk.TargetPath = $exe
    $dlnk.Arguments = "--show"
    $dlnk.IconLocation = "$exe,0"
    $dlnk.WorkingDirectory = $helperDst
    $dlnk.Save()
  }

  $uninstallBat = Join-Path $dataDir "uninstall.bat"
  if (Test-Path $uninstallBat) {
    $unlnk = $ws.CreateShortcut((Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\卸载 DanmuDock.lnk"))
    $unlnk.TargetPath = $uninstallBat
    $unlnk.IconLocation = "$exe,0"
    $unlnk.WorkingDirectory = $dataDir
    $unlnk.Save()
  }
}

Write-Host "已安装：$exe"
Write-Host "渲染器：$(Join-Path $rendererDst 'bili_danmaku.py')"
if (Test-Path (Join-Path $macast "macast_setting.json")) {
  Write-Warning "请退出并重新启动 Macast，渲染器切换才会生效。"
}
