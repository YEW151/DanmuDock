"""列出某 PID 的顶层窗口（调试 PotPlayer 对话框/窗口用）。"""
import ctypes
import ctypes.wintypes as w
import sys

pid = int(sys.argv[1])
u = ctypes.WinDLL("user32", use_last_error=True)
CB = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
u.EnumWindows.argtypes = [CB, w.LPARAM]
u.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
u.GetWindowTextLengthW.argtypes = [w.HWND]
u.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
u.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
u.IsWindowVisible.argtypes = [w.HWND]
u.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]

rows = []
def cb(hwnd, _):
    p = w.DWORD()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
    if p.value != pid:
        return True
    n = max(0, u.GetWindowTextLengthW(hwnd))
    title = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(hwnd, title, n + 1)
    cls = ctypes.create_unicode_buffer(256)
    u.GetClassNameW(hwnd, cls, 256)
    r = w.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))
    rows.append((int(hwnd), bool(u.IsWindowVisible(hwnd)), cls.value, title.value,
                 r.left, r.top, r.right - r.left, r.bottom - r.top))
    return True

u.EnumWindows(CB(cb), 0)
for hwnd, visible, cls, title, left, top, width, height in rows:
    print("hwnd=%d visible=%s class=%s title=%r rect=%d,%d,%dx%d"
          % (hwnd, visible, cls, title, left, top, width, height))
