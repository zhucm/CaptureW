"""Per-screen selection and explicit logical-to-pixel cropping."""

import ctypes
import os
import sys
from ctypes import wintypes

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QPainter, QPen, QPixmap, QRegion
from PySide6.QtWidgets import QApplication, QWidget


def native_window_rect(handle, exclude_own=True):
    if sys.platform != "win32":
        return QRect()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetShellWindow.restype = wintypes.HWND
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    if not handle or handle == user32.GetShellWindow() or not user32.IsWindowVisible(handle) or user32.IsIconic(handle):
        return QRect()
    process = wintypes.DWORD()
    user32.GetWindowThreadProcessId(handle, ctypes.byref(process))
    if exclude_own and process.value == os.getpid():
        return QRect()
    name = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(handle, name, len(name))
    if name.value in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
        return QRect()
    rect = wintypes.RECT()
    dwm = ctypes.WinDLL("dwmapi")
    dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    dwm.DwmGetWindowAttribute.restype = ctypes.c_long
    cloaked = wintypes.DWORD()
    if dwm.DwmGetWindowAttribute(handle, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)) == 0 and cloaked.value:
        return QRect()
    if dwm.DwmGetWindowAttribute(handle, 9, ctypes.byref(rect), ctypes.sizeof(rect)) != 0:
        if not user32.GetWindowRect(handle, ctypes.byref(rect)):
            return QRect()
    return QRect(rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)


def visible_windows(exclude_own=True):
    if sys.platform != "win32":
        return []
    windows = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    @callback_type
    def collect(handle, parameter):
        rect = native_window_rect(handle, exclude_own=exclude_own)
        if not rect.isEmpty():
            windows.append((handle, rect))
        return True

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.EnumWindows(collect, 0)
    return windows


def pixel_rect(selection: QRect, logical_size, pixel_size) -> QRect:
    bounds = QRect(QPoint(0, 0), logical_size)
    selection = selection.normalized().intersected(bounds)
    if selection.isEmpty():
        return QRect()
    sx = pixel_size.width() / logical_size.width()
    sy = pixel_size.height() / logical_size.height()
    left = round(selection.x() * sx)
    top = round(selection.y() * sy)
    right = round((selection.x() + selection.width()) * sx)
    bottom = round((selection.y() + selection.height()) * sy)
    return QRect(left, top, right - left, bottom - top)


def crop_snapshot(snapshot: QPixmap, selection: QRect, logical_size) -> QPixmap:
    result = snapshot.copy(pixel_rect(selection, logical_size, snapshot.size()))
    result.setDevicePixelRatio(1)
    return result


class SelectionOverlay(QWidget):
    selected = Signal(QPixmap, QPoint, object)
    canceled = Signal()

    def __init__(self, geometry: QRect, snapshot: QPixmap, active_window=None, windows=None):
        super().__init__(None, Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool)
        self.snapshot = snapshot
        self.setWindowTitle(f"CaptureW · 框选截图 · {geometry.x()},{geometry.y()}")
        self.origin = None
        self.dragging = False
        self.windows = windows
        self.window_handle = None
        self.window_pixels = QRect()
        self.window_selection = QRect()
        self.setGeometry(geometry)
        self.set_window(active_window or QRect())
        self.selection = QRect()
        self._label = (QRect(), "")
        self._selection_dragging = False
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.hover_window(self.mapFromGlobal(QCursor.pos()))

    def set_window(self, rect):
        self.window_pixels = QRect()
        self.window_selection = QRect()
        if not rect.isEmpty():
            geometry = self.geometry()
            # Windows/Qt screen origins stay in native desktop coordinates; only sizes scale.
            self.window_pixels = rect.translated(-geometry.topLeft()).intersected(self.snapshot.rect())
            sx, sy = geometry.width() / self.snapshot.width(), geometry.height() / self.snapshot.height()
            rect = self.window_pixels
            self.window_selection = QRect(round(rect.x() * sx), round(rect.y() * sy),
                                          round((rect.x() + rect.width()) * sx) - round(rect.x() * sx),
                                          round((rect.y() + rect.height()) * sy) - round(rect.y() * sy))

    def hover_window(self, point):
        self.dragging = False
        if self.windows is not None:
            origin = self.geometry().topLeft()
            native_point = QPoint(origin.x() + round(point.x() * self.snapshot.width() / self.width()),
                                  origin.y() + round(point.y() * self.snapshot.height() / self.height()))
            self.window_handle, rect = next(((handle, rect) for handle, rect in self.windows if rect.contains(native_point)),
                                            (None, QRect()))
            self.set_window(rect)
        self.set_selection(self.window_selection if self.window_selection.contains(point) else QRect())

    def set_selection(self, rect):
        if self.selection == rect and self._selection_dragging == self.dragging:
            return
        self._selection_dragging = self.dragging
        old = self.selection
        self.selection = QRect(rect)
        previous, _ = self._label
        self._label = self.selection_label()
        dirty = QRegion(previous) | QRegion(self._label[0])
        # Only the unchanged interior has identical pixels in both frames.
        interior = old.intersected(rect).adjusted(3, 3, -3, -3)
        area = QRegion()
        for box in (old, rect):
            if not box.isEmpty():
                area |= QRegion(box.adjusted(-2, -2, 2, 2))
        self.update(dirty | (area - QRegion(interior)))

    def selection_label(self):
        if self.selection.isEmpty():
            return QRect(), ""
        window_hint = not self.dragging and self.selection == self.window_selection
        physical = self.window_pixels if window_hint else pixel_rect(self.selection, self.size(), self.snapshot.size())
        action = "单击截取窗口" if window_hint else "松开鼠标悬挂"
        text = f"{physical.width()} × {physical.height()} px · {action}"
        width = self.fontMetrics().horizontalAdvance(text) + 24
        x = max(8, min(self.selection.x(), self.width() - width - 8))
        y = max(60, self.selection.y() - 38)
        return QRect(x, y, width, 30), text

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.drawPixmap(self.rect(), self.snapshot)
        painter.save()
        painter.setClipRegion(QRegion(self.rect()) - QRegion(self.selection))
        painter.fillRect(self.rect(), QColor(5, 11, 20, 145))
        painter.restore()
        if not self.selection.isEmpty():
            painter.setPen(QPen(QColor("#77f2c0"), 2))
            painter.drawRect(self.selection.adjusted(0, 0, -1, -1))
            label, text = self._label
            painter.fillRect(label, QColor("#142333"))
            painter.setPen(QColor("#f2f7fc"))
            painter.drawText(label, Qt.AlignmentFlag.AlignCenter, text)
        painter.fillRect(QRect(16, 16, min(520, self.width() - 32), 36), QColor("#142333"))
        painter.setPen(QColor("#eef5fc"))
        painter.drawText(QRect(28, 16, self.width() - 56, 36),
                         Qt.AlignmentFlag.AlignVCenter,
                         "悬停识别窗口 · 单击截取 · 拖动框选 · Esc / 右键取消")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            self.canceled.emit()
        elif event.button() == Qt.MouseButton.LeftButton:
            self.origin = event.position().toPoint()
            self.dragging = False
            self.hover_window(self.origin)

    def mouseMoveEvent(self, event):
        if self.origin is not None:
            point = event.position().toPoint()
            self.dragging |= (point - self.origin).manhattanLength() >= QApplication.startDragDistance()
            if self.dragging:
                self.update_selection(point)
        else:
            self.hover_window(event.position().toPoint())

    def update_selection(self, point):
        rect = QRect(min(self.origin.x(), point.x()), min(self.origin.y(), point.y()),
                     abs(point.x() - self.origin.x()), abs(point.y() - self.origin.y()))
        self.set_selection(rect.intersected(self.rect()))

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self.origin is None:
            return
        point = event.position().toPoint()
        self.dragging |= (point - self.origin).manhattanLength() >= QApplication.startDragDistance()
        if not self.dragging and self.window_selection.contains(self.origin) and self.window_selection.contains(point):
            self.origin = None
            image = self.snapshot.copy(self.window_pixels)
            image.setDevicePixelRatio(1)
            self.selected.emit(image, self.mapToGlobal(self.window_selection.topLeft()), self.window_selection.size())
            return
        self.update_selection(event.position().toPoint())
        self.origin = None
        if self.selection.width() < 5 or self.selection.height() < 5:
            self.set_selection(QRect())
            return
        image = crop_snapshot(self.snapshot, self.selection, self.size())
        self.selected.emit(image, self.mapToGlobal(self.selection.topLeft()), self.selection.size())

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.canceled.emit()
