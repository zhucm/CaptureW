"""Capture controller, compact launcher, and tray lifecycle."""

import sys
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QMainWindow, QMenu, QMessageBox, QPushButton,
                               QSystemTrayIcon, QVBoxLayout, QWidget)

from .capture import SelectionOverlay, visible_windows
from .hotkeys import Hotkeys
from .pin import PinWindow
from .shelf import HangingShelf
from .session import DEFAULT_SESSION_PATH, load_session, save_session, session_snapshot


STYLE = """
QWidget { font-family: 'Microsoft YaHei UI', 'Segoe UI'; font-size: 13px; color: #dfe8f1; }
QMainWindow, QWidget#root { background: #101821; }
QLabel#eyebrow { color: #78e6b7; font-size: 11px; font-weight: 700; }
QLabel#title { font-size: 31px; font-weight: 700; color: #f1f6fa; }
QLabel#subtitle { color: #92a2b4; font-size: 13px; }
QLabel#badge { color: #85e9bc; background: #203b33; border-radius: 11px; padding: 5px 12px; }
QLabel#section { font-size: 14px; font-weight: 600; }
QLabel#muted { color: #8fa1b4; font-size: 12px; }
QLabel#status { color: #9cadbf; background: #15212d; border-radius: 8px; padding: 12px; }
QFrame#card { background: #192531; border: 1px solid #2a3948; border-radius: 12px; }
QPushButton { background: #223241; border: 1px solid #334759; border-radius: 8px; padding: 11px 16px; }
QPushButton:hover { background: #2d4355; border-color: #5e8c88; }
QPushButton:pressed { background: #172b37; }
QPushButton:disabled { color: #627587; background: #192531; border-color: #2a3948; }
QPushButton#capture { background: #7ce9ba; color: #10251c; border: 0; font-size: 17px; font-weight: 700; padding: 21px; }
QPushButton#capture:hover { background: #a0f5d1; }
QPushButton#capture:disabled { background: #416a59; }
QPushButton#quiet { border: 0; background: transparent; color: #8fa1b4; padding: 4px; }
QPushButton#quiet:hover { color: #eef5fb; }
QMenu { background: #192531; border: 1px solid #334759; padding: 5px; }
QMenu::item { padding: 8px 22px; }
QMenu::item:selected { background: #2d4355; }
QMenuBar { background: #101821; color: #9cadbf; }
QMenuBar::item:selected { background: #223241; }
QToolTip { background: #203242; color: #f4f7fa; border: 1px solid #456; }
"""


def app_icon():
    icon = QIcon()
    for size in (16, 20, 24, 28, 32, 40, 48, 64, 128, 256):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(size / 16, size / 16)
        painter.setBrush(QColor("#7ce9ba"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(QRectF(0, 0, 16, 16), 4, 4)
        painter.translate(8, 8)
        painter.setPen(QPen(QColor("#102b30"), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for _ in range(4):
            painter.drawLine(-5, -2, -5, -5)
            painter.drawLine(-5, -5, -2, -5)
            painter.rotate(90)
        painter.drawLine(-2, 0, 2, 0)
        painter.drawLine(0, -2, 0, 2)
        painter.end()
        icon.addPixmap(pixmap)
    return icon


class Launcher(QMainWindow):
    def __init__(self, controller):
        super().__init__()
        self.controller = controller
        self.setWindowTitle("CaptureW · 截图悬挂")
        self.setMinimumWidth(540)
        self.resize(580, 650)
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(30, 28, 30, 22)
        layout.setSpacing(18)
        top = QHBoxLayout()
        name = QLabel("CAPTUREW / 桌面截图工具")
        name.setObjectName("eyebrow")
        top.addWidget(name)
        top.addStretch()
        badge = QLabel("MVP 01")
        badge.setObjectName("badge")
        top.addWidget(badge)
        layout.addLayout(top)
        title = QLabel("截下来，悬挂起来。")
        title.setObjectName("title")
        layout.addWidget(title)
        subtitle = QLabel("把截图夹在屏幕顶部的照片绳上，点击缩略图看大图。")
        subtitle.setObjectName("subtitle")
        layout.addWidget(subtitle)
        self.capture_button = QPushButton("＋  框选截图    Ctrl + Alt + A")
        self.capture_button.setObjectName("capture")
        self.capture_button.clicked.connect(controller.start_capture)
        layout.addWidget(self.capture_button)
        actions = QHBoxLayout()
        for text, callback in [("粘贴图片", controller.pin_clipboard), ("打开图片", controller.open_image)]:
            button = QPushButton(text)
            button.clicked.connect(callback)
            actions.addWidget(button)
        layout.addLayout(actions)
        card = QFrame()
        card.setObjectName("card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(18, 16, 18, 16)
        card_layout.setSpacing(12)
        row = QHBoxLayout()
        self.count_label = QLabel("当前没有悬浮贴图")
        self.count_label.setObjectName("section")
        row.addWidget(self.count_label)
        row.addStretch()
        self.toggle_button = QPushButton("隐藏全部")
        self.toggle_button.clicked.connect(controller.toggle_pins)
        row.addWidget(self.toggle_button)
        card_layout.addLayout(row)
        hint = QLabel("顶部固定照片绳 · 拖动缩略图排布 · 下拉删除需确认")
        hint.setObjectName("muted")
        card_layout.addWidget(hint)
        layout.addWidget(card)
        heading = QLabel("照片绳与大图操作")
        heading.setObjectName("section")
        layout.addWidget(heading)
        for action, key in [("查看 / 收起大图", "点击缩略图 / Esc 或收起"),
                            ("文字 / 图形标注", "大图“标注” / 右键编辑标注"),
                            ("缩略图位置 / 删除", "左右拖动 / 下拉或右上角删除"),
                            ("移动 / 缩放大图", "拖动 / 滚轮；Ctrl + 滚轮透明度"),
                            ("复制、保存、移除", "右键缩略图；大图有工具条"),
                            ("恢复原始大小", "双击图片"), ("隐藏 / 恢复全部", "Ctrl + Alt + H")]:
            row = QHBoxLayout()
            label = QLabel(action)
            label.setObjectName("muted")
            row.addWidget(label)
            row.addStretch()
            row.addWidget(QLabel(key))
            layout.addLayout(row)
        layout.addStretch()
        self.status = QLabel("就绪 · 截图列表自动保存在本机，下次启动时恢复。")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        footer = QHBoxLayout()
        note = QLabel("本地运行 · 无上传")
        note.setObjectName("muted")
        footer.addWidget(note)
        footer.addStretch()
        hide = QPushButton("收起到托盘")
        hide.setObjectName("quiet")
        hide.clicked.connect(self.close)
        footer.addWidget(hide)
        layout.addLayout(footer)
        menu = self.menuBar().addMenu("应用")
        menu.addAction("退出 CaptureW", controller.quit)

    def closeEvent(self, event):
        if self.controller.tray and self.controller.tray.isVisible():
            self.hide()
            event.ignore()
            if not self.controller.tray_tip_shown:
                self.controller.tray.showMessage("CaptureW 仍在运行", "点击托盘图标可重新打开；右键可退出。")
                self.controller.tray_tip_shown = True
        else:
            self.controller.quit()
            event.accept()


class Controller:
    def __init__(self, app, enable_system=True, session_path=None):
        self.app = app
        self.pins = []
        self.shelves = {}
        self.overlays = []
        self.hidden = False
        self.capturing = False
        self.restore_windows = []
        self.tray = None
        self.hotkeys = None
        self.tray_tip_shown = False
        self.session_path = session_path if session_path is not None else (DEFAULT_SESSION_PATH if enable_system else None)
        self._loading_session = False
        self._quitting = False
        self._session_dirty = False
        self._session_writer = ThreadPoolExecutor(max_workers=1)
        self._session_job = None
        self._png_cache = {}
        self.session_timer = QTimer()
        self.session_timer.setSingleShot(True)
        self.session_timer.timeout.connect(self.auto_save)
        self.window = Launcher(self)
        self.window.setWindowIcon(app_icon())
        if enable_system:
            self.setup_tray()
            self.hotkeys = Hotkeys(app, {1: self.start_capture, 2: self.toggle_pins})
            if self.hotkeys.failures:
                self.message("；".join(self.hotkeys.failures) + "。可使用窗口或托盘按钮。")
        self.refresh()
        self.restore_session()

    def schedule_session_save(self):
        if self.session_path is not None and not self._loading_session and not self._quitting:
            self._session_dirty = True
            self.session_timer.start(350)

    def auto_save(self):
        if self._session_job is not None:
            if not self._session_job.done():
                self.session_timer.start(50)
                return
            if not self.finish_save():
                return
        if self._session_dirty:
            snapshot = session_snapshot(self.pins, self.shelves, self._png_cache)
            self._session_job = self._session_writer.submit(save_session, self.session_path, snapshot, self._png_cache)
            self._session_dirty = False
            self.session_timer.start(50)

    def finish_save(self):
        job, self._session_job = self._session_job, None
        try:
            job.result()
        except Exception as error:
            self._session_dirty = True
            self.message(f"截图列表保存失败：{error}")
            return False
        return True

    def persist_session(self):
        self.session_timer.stop()
        if self._session_job is not None and not self.finish_save():
            return False
        if self.session_path is None or self._loading_session or not self._session_dirty:
            return True
        try:
            save_session(self.session_path, session_snapshot(self.pins, self.shelves, self._png_cache), self._png_cache)
            self._session_dirty = False
        except (OSError, ValueError) as error:
            self.message(f"截图列表保存失败：{error}")
            return False
        return True

    def restore_session(self):
        if self.session_path is None:
            return
        self._loading_session = True
        try:
            entries = load_session(self.session_path, self._png_cache)
            for image, size, screen_name in entries:
                screen = next((s for s in self.app.screens() if s.name() == screen_name), self.app.primaryScreen())
                self.add_pin(image, screen.geometry().center(), size)
            if entries:
                self.message(f"已恢复上次的 {len(self.pins)} 张截图。")
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            self.message(f"截图列表加载失败：{error}")
        finally:
            self._loading_session = False

    def setup_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(app_icon(), self.window)
        self.tray.setToolTip("CaptureW · Ctrl+Alt+A 截图")
        menu = QMenu(self.window)
        menu.addAction("框选截图  Ctrl+Alt+A", self.start_capture)
        menu.addAction("粘贴图片", self.pin_clipboard)
        menu.addAction("打开图片…", self.open_image)
        menu.addSeparator()
        self.tray_toggle = menu.addAction("隐藏全部  Ctrl+Alt+H", self.toggle_pins)
        menu.addAction("打开主窗口", self.show_window)
        menu.addSeparator()
        menu.addAction("退出 CaptureW", self.quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self.tray_activated)
        self.tray.show()

    def tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.show_window()

    def show_window(self):
        if self.capturing:
            return
        self.window.showNormal()
        self.window.raise_()
        self.window.activateWindow()

    def message(self, text):
        self.window.status.setText(text)

    def refresh(self):
        count = len(self.pins)
        self.window.count_label.setText(f"{count} 张贴图 · {'已隐藏' if self.hidden else '悬挂中'}" if count else "当前没有悬浮贴图")
        label = "恢复全部" if self.hidden else "隐藏全部"
        self.window.toggle_button.setText(label)
        self.window.toggle_button.setEnabled(bool(count) and not self.capturing)
        if self.tray:
            self.tray_toggle.setText(label + "  Ctrl+Alt+H")
            self.tray_toggle.setEnabled(bool(count) and not self.capturing)

    def add_pin(self, pixmap, position=None, logical_size=None):
        if pixmap.isNull():
            self.message("未读取到有效图片。")
            return None
        pin = PinWindow(pixmap, logical_size)
        pin.shelf_managed = True
        pin.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        pin.closed.connect(self.remove_pin)
        pin.changed.connect(lambda: self.message("已复制图片，包含全部标注。"))
        pin.image_changed.connect(self.schedule_session_save)
        self.pins.append(pin)
        screen = self.app.screenAt(position) if position is not None else self.app.primaryScreen()
        screen = screen or self.app.primaryScreen()
        shelf = self.shelves.get(screen)
        if shelf is None:
            shelf = HangingShelf(screen)
            shelf.hide_requested.connect(self.toggle_pins)
            self.shelves[screen] = shelf
        removed_oldest = False
        while len(shelf.pins) >= shelf.capacity:
            shelf.pins[0].discard()
            removed_oldest = True
        shelf.add_pin(pin)
        if self.hidden:
            self.hidden = False
            for existing in self.shelves.values():
                if existing.pins:
                    existing.show()
        self.refresh()
        if removed_oldest:
            self.message("已删除最早的一个截图，新截图已悬挂。")
            shelf.show_notice("已删除最早的一个截图")
        else:
            self.message(f"已夹到顶部照片绳 · 点击缩略图查看 {pixmap.width()} × {pixmap.height()} px 原图。")
        self.schedule_session_save()
        return pin

    def remove_pin(self, pin):
        if pin in self.pins:
            self.pins.remove(pin)
        for shelf in self.shelves.values():
            shelf.remove_pin(pin)
        if not self.pins:
            self.hidden = False
        self.refresh()

        self.schedule_session_save()

    def toggle_pins(self):
        if self.capturing or not self.pins:
            return
        self.hidden = not self.hidden
        for shelf in self.shelves.values():
            shelf.setVisible(bool(shelf.pins) and not self.hidden)
        if self.hidden:
            for pin in self.pins:
                pin.hide()
                if pin.editor is not None:
                    pin.editor.hide()
        self.refresh()

    def pin_clipboard(self):
        if self.capturing:
            return
        image = self.app.clipboard().image()
        if image.isNull():
            self.message("剪贴板里没有图片，请先复制一张图片。")
            self.show_window()
            return
        self.add_pin(QPixmap.fromImage(image))

    def open_image(self):
        if self.capturing:
            return
        path, _ = QFileDialog.getOpenFileName(self.window, "打开图片", "", "图片 (*.png *.jpg *.jpeg *.bmp *.webp)")
        if path:
            image = QPixmap(path)
            if image.isNull():
                QMessageBox.warning(self.window, "打开失败", "无法读取此图片，文件可能损坏或格式不受支持。")
            else:
                self.add_pin(image)

    def start_capture(self):
        if self.capturing:
            return
        if self.app.activeModalWidget() is not None:
            self.message("请先关闭打开或保存图片的对话框，再开始截图。")
            return
        self.capturing = True
        self.window.capture_button.setEnabled(False)
        editors = [pin.editor for pin in self.pins if pin.editor is not None]
        self.restore_windows = [w for w in [self.window, *self.pins, *self.shelves.values(), *editors] if w.isVisible()]
        for window in self.restore_windows:
            window.hide()
        self.refresh()
        # Allow DWM to present the desktop after our own windows disappear.
        QTimer.singleShot(180, self.take_snapshots)

    def take_snapshots(self):
        if not self.capturing:
            return
        windows = visible_windows()
        snapshots = [(screen, screen.grabWindow(0)) for screen in self.app.screens()]
        if not snapshots or any(image.isNull() for _, image in snapshots):
            self.finish_capture()
            self.message("截图失败：未能读取屏幕，请确认桌面会话可用。")
            self.show_window()
            return
        for screen, snapshot in snapshots:
            overlay = SelectionOverlay(screen.geometry(), snapshot, windows=windows)
            overlay.selected.connect(self.capture_selected)
            overlay.canceled.connect(self.finish_capture)
            # Bind the overlay to its actual monitor before applying logical geometry.
            overlay.winId()
            overlay.windowHandle().setScreen(screen)
            overlay.setGeometry(screen.geometry())
            overlay.hover_window(overlay.mapFromGlobal(QCursor.pos()))
            self.overlays.append(overlay)
        for overlay in self.overlays:
            overlay.show()
        target = self.app.screenAt(self.app.primaryScreen().geometry().center())
        target = self.app.screenAt(QCursor.pos()) or target
        active = next((w for w in self.overlays if w.geometry() == target.geometry()), self.overlays[0])
        active.raise_()
        active.activateWindow()
        active.setFocus()

    def capture_selected(self, pixmap, position, logical_size):
        self.finish_capture()
        pin = self.add_pin(pixmap, position, logical_size)
        if pin is not None:
            pin.open_editor()

    def finish_capture(self):
        for overlay in self.overlays:
            overlay.hide()
            overlay.close()
            overlay.deleteLater()
        self.overlays.clear()
        self.capturing = False
        for window in self.restore_windows:
            previous = window.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            window.show()
            window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, previous)
        self.restore_windows.clear()
        self.window.capture_button.setEnabled(True)
        self.refresh()

    def quit(self):
        if self._quitting:
            return
        if not self.persist_session():
            self.show_window()
            return
        self._quitting = True
        self._session_writer.shutdown()
        self.capturing = False
        for overlay in self.overlays:
            overlay.close()
        self.overlays.clear()
        for pin in list(self.pins):
            pin.discard()
        for shelf in self.shelves.values():
            shelf.close()
        if self.hotkeys:
            self.hotkeys.close()
        if self.tray:
            self.tray.hide()
        self.app.quit()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("CaptureW")
    app.setOrganizationName("CaptureW")
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setStyleSheet(STYLE)
    app.setWindowIcon(app_icon())
    app.setQuitOnLastWindowClosed(False)
    controller = Controller(app)
    controller.window.show()
    return app.exec()
