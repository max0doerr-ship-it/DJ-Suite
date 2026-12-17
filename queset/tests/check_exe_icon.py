"""CI check on the built QueSet.exe: its main window carries an icon for the taskbar (big), title bar (small) and
window class, and the exe itself has QueSet's icon embedded. Usage: python check_exe_icon.py PID"""

import ctypes
import sys
from ctypes import wintypes

pid = int(sys.argv[1])
user32 = ctypes.windll.user32
shell32 = ctypes.windll.shell32
found = []

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def cb(hwnd, _):
    p = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
    if p.value == pid and user32.IsWindowVisible(hwnd):
        buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, buf, 256)
        found.append((hwnd, buf.value))
    return True


user32.EnumWindows(WNDENUMPROC(cb), 0)
print("windows:", found)
assert found, "QueSet.exe opened no visible window"
hwnd = next(h for h, t in found if t.startswith("QueSet"))
user32.SendMessageW.restype = wintypes.LPARAM
user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
get_class = getattr(user32, "GetClassLongPtrW", None) or user32.GetClassLongW
get_class.restype = ctypes.c_void_p
big = user32.SendMessageW(hwnd, 0x007F, 1, 0)
small = user32.SendMessageW(hwnd, 0x007F, 0, 0)
cls = get_class(hwnd, -14)
print("big", big, "small", small, "class", cls)
if not (big and small and cls):
    import os
    log = os.path.join(os.environ.get("LOCALAPPDATA", ""), "QueSet", "update.log")
    print(open(log, encoding="utf-8", errors="replace").read() if os.path.exists(log) else "no log at " + log)
assert big and small and cls
n = shell32.ExtractIconExW(sys.argv[2] if len(sys.argv) > 2 else "dist\\QueSet\\QueSet.exe", -1, None, None, 0)
print("icons in exe:", n)
assert n >= 1
import os
log = os.path.join(os.environ.get("LOCALAPPDATA", ""), "QueSet", "update.log")
lines = [ln for ln in open(log, encoding="utf-8", errors="replace") if "window icon" in ln]
print("".join(lines[-2:]))
assert lines and "pin=True" in lines[-1], "taskbar pin properties weren't set"
print("icon check ok")
