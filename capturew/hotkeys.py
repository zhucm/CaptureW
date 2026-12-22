"""Windows thread-message hotkeys; no global keyboard hooks."""

import ctypes
import sys
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, QTimer


class Hotkeys(QAbstractNativeEventFilter):
    def __init__(self, app, callbacks):
        super().__init__()
        self.callbacks = callbacks
        self.registered = []
        self.failures = []
        self.app = app
        self.user32 = None
        if sys.platform != "win32":
            self.failures = ["当前平台不支持 Windows 全局快捷键"]
            return
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        self.user32.RegisterHotKey.restype = wintypes.BOOL
        self.user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user32.UnregisterHotKey.restype = wintypes.BOOL
        app.installNativeEventFilter(self)
        for key_id, key, name in [(1, ord("A"), "Ctrl+Alt+A"),
                                  (2, ord("H"), "Ctrl+Alt+H")]:
            if self.user32.RegisterHotKey(None, key_id, 0x4000 | 0x0001 | 0x0002, key):
                self.registered.append(key_id)
            else:
                self.failures.append(f"{name} 注册失败（错误 {ctypes.get_last_error()}，可能已被占用）")

    def nativeEventFilter(self, event_type, message):
        if bytes(event_type) in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x0312 and msg.wParam in self.registered:
                QTimer.singleShot(0, self.callbacks[msg.wParam])
                return True, 0
        return False, 0

    def close(self):
        if self.user32:
            for key_id in self.registered:
                self.user32.UnregisterHotKey(None, key_id)
            self.registered.clear()
            self.app.removeNativeEventFilter(self)
