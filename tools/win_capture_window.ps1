param(
    [Parameter(Mandatory = $true)][int]$ProcessId,
    [Parameter(Mandatory = $true)][string]$Out
)
# 只截指定进程主窗口的客户区（不含标题栏/桌面其他窗口）。
# 用法：powershell -File win_capture_window.ps1 -ProcessId 596 -Out C:\Temp\p.png
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class Win32Cap {
 [DllImport("user32.dll")] public static extern bool GetClientRect(IntPtr hWnd, out RECT rect);
 [DllImport("user32.dll")] public static extern bool ClientToScreen(IntPtr hWnd, ref POINT point);
 [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
 [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
 [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
 [DllImport("user32.dll")] public static extern void SwitchToThisWindow(IntPtr hWnd, bool fAltTab);
 [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
 [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
}
"@
$p = Get-Process -Id $ProcessId -ErrorAction Stop
$h = $p.MainWindowHandle
if ($h -eq 0) { throw "process $ProcessId has no main window" }
[Win32Cap]::ShowWindow($h, 9) | Out-Null
[Win32Cap]::SwitchToThisWindow($h, $true)
[Win32Cap]::SetForegroundWindow($h) | Out-Null
Start-Sleep -Milliseconds 800
$rect = New-Object Win32Cap+RECT
[Win32Cap]::GetClientRect($h, [ref]$rect) | Out-Null
$point = New-Object Win32Cap+POINT
$point.X = 0
$point.Y = 0
[Win32Cap]::ClientToScreen($h, [ref]$point) | Out-Null
$w = $rect.Right - $rect.Left
$ht = $rect.Bottom - $rect.Top
if ($w -le 0 -or $ht -le 0) { throw "bad client rect $w x $ht" }
$bmp = New-Object System.Drawing.Bitmap($w, $ht)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($point.X, $point.Y, 0, 0, $bmp.Size)
$bmp.Save($Out, [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose()
$bmp.Dispose()
"$Out|$($point.X),$($point.Y),$w,$ht|foreground=$([Win32Cap]::GetForegroundWindow() -eq $h)"
