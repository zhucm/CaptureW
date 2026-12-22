"""Exercise our own Qt windows and capture backend on a real Windows desktop."""

import ctypes
import json
import sys
from ctypes import wintypes
from pathlib import Path

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from capturew.app import Controller, STYLE
from capturew.capture import pixel_rect


def verify(enable_system=True):
    if sys.platform != "win32":
        raise RuntimeError("This verification requires a Windows desktop.")
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setStyleSheet(STYLE)
    controller = Controller(app, enable_system=enable_system)
    marker = QWidget(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
    marker.setWindowTitle("CaptureW verification marker")
    marker.setStyleSheet("background: rgb(32, 177, 133);")
    marker.resize(360, 220)
    marker.winId()
    artifacts = Path(__file__).resolve().parents[1] / "artifacts"
    artifacts.mkdir(exist_ok=True)
    results = []
    try:
        if enable_system:
            assert controller.hotkeys.registered == [1, 2], controller.hotkeys.failures
        controller.window.show()
        QTest.qWait(150)
        assert controller.window.grab().save(str(artifacts / "launcher.png"))

        for screen in app.screens():
            marker.windowHandle().setScreen(screen)
            marker.move(screen.availableGeometry().center() - QPoint(180, 110))
            marker.show()
            marker.raise_()
            QTest.qWait(200)
            controller.start_capture()
            QTest.qWait(450)
            assert controller.capturing
            overlay = next(w for w in controller.overlays if w.geometry() == screen.geometry())
            start = marker.pos() - screen.geometry().topLeft() + QPoint(30, 30)
            end = start + QPoint(220, 140)
            expected = pixel_rect(QRect(start, end - QPoint(1, 1)), overlay.size(), overlay.snapshot.size()).size()
            QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=start)
            QTest.mouseMove(overlay, end)
            QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=end)
            QTest.qWait(100)
            assert not controller.capturing
            pin = controller.pins[-1]
            assert pin.source.size() == expected, (pin.source.size(), expected)
            actual_color = pin.source.toImage().pixelColor(expected.width() // 2, expected.height() // 2)
            assert actual_color == QColor(32, 177, 133), actual_color.name()
            assert pin.source.devicePixelRatio() == 1
            shelf = controller.shelves[screen]
            assert shelf.isVisible() and not pin.isVisible()
            card = next(card for card in shelf.cards() if card[0] is pin)
            QTest.mouseClick(shelf, Qt.MouseButton.LeftButton, pos=card[1].map(card[2].center()).toPoint())
            assert pin.isVisible()
            QTest.keyClick(pin, Qt.Key.Key_Escape)
            assert not pin.isVisible() and pin in shelf.pins
            results.append({"logical_screen": [screen.geometry().width(), screen.geometry().height()],
                            "dpi_scale": screen.devicePixelRatio(),
                            "cropped_pixels": [expected.width(), expected.height()],
                            "pixel_color": actual_color.name()})

        # Deliver a WM_HOTKEY to our own GUI thread to verify Qt's native filter path.
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.PostThreadMessageW.restype = wintypes.BOOL
        thread_id = kernel32.GetCurrentThreadId()

        def dispatch(key_id):
            if enable_system:
                assert user32.PostThreadMessageW(thread_id, 0x0312, key_id, 0)
            else:
                {1: controller.start_capture, 2: controller.toggle_pins}[key_id]()
            QTest.qWait(100)

        dispatch(2)
        assert controller.hidden and all(not pin.isVisible() for pin in controller.pins)
        assert all(not shelf.isVisible() for shelf in controller.shelves.values())
        dispatch(2)
        assert not controller.hidden and all(shelf.isVisible() for shelf in controller.shelves.values())
        dispatch(1)
        QTest.qWait(450)
        assert controller.capturing and controller.overlays
        QTest.keyClick(controller.overlays[0], Qt.Key.Key_Escape)
        assert not controller.capturing
        print(json.dumps({"screens": results, "registered_hotkeys": controller.hotkeys.registered if enable_system else "skipped",
                          "native_hotkey_dispatch": "passed" if enable_system else "skipped",
                          "thumbnail_preview_and_collapse": "passed", "cancel_and_restore": "passed",
                          "tray_available": controller.tray is not None}, ensure_ascii=False))
    finally:
        marker.close()
        controller.quit()
        app.processEvents()


if __name__ == "__main__":
    verify(enable_system="--skip-hotkeys" not in sys.argv)
