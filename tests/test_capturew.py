import math
import os
from pathlib import Path
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QAbstractAnimation, QCoreApplication, QEvent, QPoint, QPointF, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QContextMenuEvent, QImage, QLinearGradient, QMouseEvent, QPaintEvent, QPainter, QPixmap, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton, QWidget

from capturew.app import Controller, STYLE
from capturew.capture import SelectionOverlay, crop_snapshot, pixel_rect, visible_windows


class CaptureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.app.setStyleSheet(STYLE)
        cls.artifacts = Path(__file__).resolve().parents[1] / "artifacts"
        cls.artifacts.mkdir(exist_ok=True)

    def setUp(self):
        self.controller = Controller(self.app, enable_system=False)

    def tearDown(self):
        for pin in list(self.controller.pins):
            pin.discard()
        for shelf in self.controller.shelves.values():
            shelf.close()
            shelf.deleteLater()
        for overlay in self.controller.overlays:
            overlay.close()
            overlay.deleteLater()
        self.controller.window.hide()
        self.controller.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def image(self, width=400, height=240):
        image = QImage(width, height, QImage.Format.Format_ARGB32)
        image.fill(QColor("#2482bd"))
        image.setPixelColor(40, 30, QColor("#ed6b57"))
        return QPixmap.fromImage(image)

    def test_overlay_damage_covers_old_and_new_borders_and_labels(self):
        overlay = SelectionOverlay(QRect(0, 0, 800, 600), self.image(800, 600),
                                   windows=[(1, QRect(0, 0, 700, 500))])
        overlay.hover_window(QPoint(100, 100))
        with patch.object(overlay, "update") as update:
            overlay.hover_window(QPoint(120, 100))
            update.assert_not_called()
            overlay.origin = QPoint(100, 180)
            overlay.dragging = True
            overlay.update_selection(QPoint(550, 440))
            previous = overlay.grab()
            overlay.update_selection(QPoint(560, 460))
            dirty = update.call_args.args[0]
            self.assertFalse(dirty.contains(QPoint(250, 250)))
            expected = overlay.grab()
            with QPainter(previous) as painter:
                painter.setClipRegion(dirty)
                painter.drawPixmap(0, 0, expected)
            self.assertEqual(previous.toImage(), expected.toImage())
        overlay.close()

    def test_windows_shelf_skips_unused_masks_and_reuses_decorations(self):
        self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        shelf._pixel_hit_testing = True
        with patch.object(shelf, "input_region", wraps=shelf.input_region) as region:
            shelf.animate_breeze(.2)
            shelf.grab()
            keys = {index: image.cacheKey() for index, image in shelf._artwork.items()}
            shelf.animate_breeze(.35)
            shelf.grab()
            region.assert_not_called()
            self.assertIn("frame", keys)
            self.assertEqual(keys, {index: image.cacheKey() for index, image in shelf._artwork.items()})

    def test_dpi_crop_preserves_exact_pixels_and_removes_dpr(self):
        snapshot = self.image(800, 600)
        snapshot.setDevicePixelRatio(2)
        crop = crop_snapshot(snapshot, QRect(20, 15, 100, 60), QSize(400, 300))
        self.assertEqual(crop.size(), QSize(200, 120))
        self.assertEqual(crop.devicePixelRatio(), 1)
        self.assertEqual(crop.toImage().pixelColor(0, 0), QColor("#ed6b57"))

    def test_fractional_scaling_clips_and_rounds_edges(self):
        self.assertEqual(pixel_rect(QRect(-10, -5, 110, 65), QSize(400, 300), QSize(600, 450)),
                         QRect(0, 0, 150, 90))
        self.assertEqual(pixel_rect(QRect(11, 13, 101, 71), QSize(400, 300), QSize(600, 450)),
                         QRect(16, 20, 152, 106))
        self.assertTrue(pixel_rect(QRect(500, 500, 10, 10), QSize(400, 300), QSize(600, 450)).isEmpty())

    def test_drag_selection_on_negative_coordinate_monitor(self):
        overlay = SelectionOverlay(QRect(-400, 0, 400, 240), self.image())
        self.controller.overlays.append(overlay)
        results = []
        overlay.selected.connect(lambda pixmap, point, size: results.append((pixmap, point, size)))
        overlay.show()
        QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=QPoint(160, 120))
        QTest.mouseMove(overlay, QPoint(20, 30))
        QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=QPoint(20, 30))
        self.assertEqual(len(results), 1)
        pixmap, point, size = results[0]
        self.assertEqual(size, QSize(140, 90))
        self.assertEqual(pixmap.size(), size)
        self.assertEqual(point, QPoint(-380, 30))
        QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=QPoint(20, 30))
        QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=QPoint(160, 120))
        self.assertEqual(results[1][0].size(), pixmap.size())
        self.assertEqual(results[1][1], point)

    def test_escape_cancels_without_a_pin(self):
        overlay = SelectionOverlay(QRect(0, 0, 400, 240), self.image())
        self.controller.overlays.append(overlay)
        self.controller.capturing = True
        overlay.canceled.connect(self.controller.finish_capture)
        overlay.show()
        QTest.keyClick(overlay, Qt.Key.Key_Escape)
        self.assertFalse(self.controller.capturing)
        self.assertEqual(self.controller.overlays, [])
        self.assertEqual(len(self.controller.pins), 0)

    def test_tiny_selection_does_not_create_a_pin(self):
        overlay = SelectionOverlay(QRect(0, 0, 400, 240), self.image())
        self.controller.overlays.append(overlay)
        selected = []
        overlay.selected.connect(lambda *args: selected.append(args))
        QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=QPoint(20, 20))
        QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=QPoint(21, 21))
        self.assertEqual(selected, [])

    def test_click_active_window_preserves_exact_fractional_dpi_pixels(self):
        snapshot = self.image(700, 420)
        snapshot.setDevicePixelRatio(1.75)
        overlay = SelectionOverlay(QRect(-800, 100, 400, 240), snapshot, QRect(-735, 151, 211, 131))
        self.controller.overlays.append(overlay)
        selected = []
        overlay.selected.connect(lambda *args: selected.append(args))
        point = overlay.window_selection.center()
        QApplication.sendEvent(overlay, QMouseEvent(QEvent.Type.MouseMove, QPointF(point),
                              QPointF(overlay.mapToGlobal(point)), Qt.MouseButton.NoButton,
                              Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
        self.assertEqual(overlay.selection, overlay.window_selection)
        QTest.mouseClick(overlay, Qt.MouseButton.LeftButton, pos=point)
        self.assertEqual(len(selected), 1)
        image, position, size = selected[0]
        self.assertEqual(image.size(), QSize(211, 131))
        self.assertEqual(image.devicePixelRatio(), 1)
        expected = snapshot.copy(QRect(65, 51, 211, 131))
        expected.setDevicePixelRatio(1)
        self.assertEqual(image.toImage(), expected.toImage())
        self.assertEqual(position, QPoint(-763, 129))

    def test_drag_inside_detected_window_still_selects_custom_rectangle(self):
        overlay = SelectionOverlay(QRect(0, 0, 400, 240), self.image(), QRect(20, 20, 350, 200))
        self.controller.overlays.append(overlay)
        selected = []
        overlay.selected.connect(lambda *args: selected.append(args))
        QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=QPoint(50, 50))
        QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=QPoint(150, 120))
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0][0].size(), QSize(100, 70))
        self.assertEqual(selected[0][1], QPoint(50, 50))

    def test_active_window_outside_screen_is_clipped_and_outside_click_ignored(self):
        overlay = SelectionOverlay(QRect(0, 0, 400, 240), self.image(), QRect(-50, -30, 200, 150))
        self.controller.overlays.append(overlay)
        self.assertEqual(overlay.window_pixels, QRect(0, 0, 150, 120))
        selected = []
        overlay.selected.connect(lambda *args: selected.append(args))
        QTest.mouseClick(overlay, Qt.MouseButton.LeftButton, pos=QPoint(300, 200))
        self.assertEqual(selected, [])
        self.assertTrue(overlay.selection.isEmpty())
        QTest.mouseClick(overlay, Qt.MouseButton.LeftButton, pos=QPoint(70, 60))
        self.assertEqual(selected[0][0].size(), QSize(150, 120))

    def test_capture_records_windows_before_overlays_take_focus(self):
        target = QRect(30, 40, 100, 80)
        with patch("capturew.app.visible_windows", return_value=[(123, target)]) as detect:
            with patch("capturew.app.QTimer.singleShot"):
                self.controller.start_capture()
            self.controller.take_snapshots()
            self.assertEqual(detect.call_count, 1)
            self.assertTrue(self.controller.overlays)
            for overlay in self.controller.overlays:
                self.assertEqual(overlay.windows, [(123, target)])
            self.controller.finish_capture()

    def test_hover_switches_window_handles_and_prefers_front_window(self):
        front = QRect(120, 60, 180, 140)
        back = QRect(20, 20, 250, 180)
        overlay = SelectionOverlay(QRect(0, 0, 400, 240), self.image(), windows=[(202, front), (101, back)])
        self.controller.overlays.append(overlay)
        for point, handle, expected in [(QPoint(150, 90), 202, front), (QPoint(40, 40), 101, back),
                                        (QPoint(350, 220), None, QRect())]:
            QApplication.sendEvent(overlay, QMouseEvent(QEvent.Type.MouseMove, QPointF(point),
                                  QPointF(overlay.mapToGlobal(point)), Qt.MouseButton.NoButton,
                                  Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
            self.assertEqual(overlay.window_handle, handle)
            self.assertEqual(overlay.selection, expected)
        selected = []
        overlay.selected.connect(lambda *args: selected.append(args))
        QTest.mouseClick(overlay, Qt.MouseButton.LeftButton, pos=QPoint(40, 40))
        self.assertEqual(overlay.window_handle, 101)
        self.assertEqual(selected[0][0].size(), back.size())

    def test_drag_across_windows_keeps_custom_selection(self):
        overlay = SelectionOverlay(QRect(0, 0, 400, 240), self.image(),
                                   windows=[(202, QRect(120, 60, 180, 140)), (101, QRect(20, 20, 250, 180))])
        self.controller.overlays.append(overlay)
        selected = []
        overlay.selected.connect(lambda *args: selected.append(args))
        QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=QPoint(40, 40))
        self.shelf_mouse(overlay, QEvent.Type.MouseMove, QPointF(200, 150))
        self.assertEqual(overlay.window_handle, 101)
        self.assertEqual(overlay.selection, QRect(40, 40, 160, 110))
        QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=QPoint(200, 150))
        self.assertEqual(selected[0][0].size(), QSize(160, 110))

    def test_native_window_enumeration_captures_hovered_window(self):
        if self.app.platformName() != "windows":
            self.skipTest("Requires a Windows desktop")
        marker = QWidget(None, Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint)
        marker.setWindowTitle("CaptureW active-window verification")
        marker.setStyleSheet("background: #20b185;")
        marker.resize(360, 220)
        area = self.app.primaryScreen().availableGeometry()
        marker.move(area.topLeft() + QPoint(40, 240))
        other = QWidget(None, Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint)
        other.setWindowTitle("CaptureW second-window verification")
        other.setStyleSheet("background: #20b185;")
        other.resize(360, 220)
        other.move(marker.pos() + QPoint(420, 0))
        other.show()
        marker.show()
        marker.raise_()
        marker.activateWindow()
        try:
            QTest.qWait(100)
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.WinDLL("user32")
            user32.GetForegroundWindow.restype = wintypes.HWND
            if user32.GetForegroundWindow() == int(marker.winId()):
                marker, other = other, marker
            self.assertNotEqual(user32.GetForegroundWindow(), int(marker.winId()))
            windows = visible_windows(exclude_own=False)
            detected = dict(windows)[int(marker.winId())]
            self.assertGreaterEqual(detected.width(), 360 * marker.devicePixelRatio() - 2)
            self.assertNotIn(int(marker.winId()), dict(visible_windows()))
            with patch("capturew.app.visible_windows", return_value=windows):
                self.controller.start_capture()
                QTest.qWait(400)
                overlay = next(window for window in self.controller.overlays if window.geometry() == marker.screen().geometry())
                local = marker.mapToGlobal(marker.rect().center()) - overlay.geometry().topLeft()
                overlay.hover_window(local)
                self.assertEqual(overlay.window_handle, int(marker.winId()))
                expected = overlay.window_pixels.size()
                QTest.mouseClick(overlay, Qt.MouseButton.LeftButton, pos=overlay.window_selection.center())
            self.assertFalse(self.controller.capturing)
            pin = self.controller.pins[-1]
            self.assertEqual(pin.source.size(), expected)
            self.assertEqual(pin.source.toImage().pixelColor(expected.width() // 2, expected.height() // 2), QColor("#20b185"))
            self.assertTrue(pin.editor.isVisible())
            self.assertTrue(next(iter(self.controller.shelves.values())).isVisible())
        finally:
            marker.close()
            marker.deleteLater()
            other.close()
            other.deleteLater()

    def test_scaled_pin_copies_and_saves_original(self):
        original = self.image()
        pin = self.controller.add_pin(original)
        pin.set_scale(.5)
        pin.setWindowOpacity(.4)
        pin.copy_image()
        copied = self.app.clipboard().image()
        self.assertEqual(copied.size(), original.size())
        self.assertEqual(copied.pixelColor(40, 30), QColor("#ed6b57"))
        path = self.artifacts / "test-original.png"
        self.assertTrue(pin.save_to(path))
        saved = QImage(str(path))
        self.assertEqual(saved.size(), original.size())
        self.assertEqual(saved.pixelColor(40, 30), QColor("#ed6b57"))

    def test_preview_toolbar_uses_icons_and_rotation_buttons(self):
        pin = self.controller.add_pin(self.image())
        buttons = pin.toolbar.findChildren(QPushButton)
        self.assertEqual([button.toolTip() for button in buttons],
                         ["标注", "复制", "保存", "左旋转 90°", "右旋转 90°", "原始大小", "收起"])
        for button in buttons:
            self.assertEqual(button.text(), "")
            self.assertFalse(button.icon().isNull())
            self.assertEqual(button.accessibleName(), button.toolTip())
        buttons[3].click()
        self.assertEqual(pin.rotation, 270)
        buttons[4].click()
        self.assertEqual(pin.rotation, 0)

    def test_rotation_preserves_pixels_center_scale_and_exports(self):
        original = self.image()
        pin = self.controller.add_pin(original)
        pin.set_scale(.75)
        center = pin.geometry().center()
        changes = []
        pin.image_changed.connect(lambda: changes.append(pin.rotation))
        pin.rotate_right()
        self.assertEqual(pin.geometry().center(), center)
        self.assertEqual(pin.scale, .75)
        self.assertEqual(pin.base_size, QSize(240, 400))
        rotated = pin.rendered_image().toImage()
        self.assertEqual(rotated.size(), QSize(240, 400))
        self.assertEqual(rotated.pixelColor(209, 40), QColor("#ed6b57"))
        pin.copy_image()
        self.assertEqual(self.app.clipboard().image(), rotated)
        path = self.artifacts / "test-rotated.png"
        self.assertTrue(pin.save_to(path))
        self.assertEqual(QImage(str(path)), rotated)
        self.assertEqual(pin.source.toImage(), original.toImage())
        pin.rotate_left()
        self.assertEqual(pin.rendered_image().toImage(), original.toImage())
        pin.rotate_left()
        self.assertEqual(pin.rendered_image().toImage().pixelColor(30, 359), QColor("#ed6b57"))
        for _ in range(3):
            pin.rotate_left()
        self.assertEqual(pin.rendered_image().toImage(), original.toImage())
        self.assertEqual(pin.base_size, QSize(400, 240))
        self.assertEqual(len(changes), 6)

    def test_rotation_keeps_annotations_editable_in_original_coordinates(self):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QTransform

        pin = self.controller.add_pin(self.image())
        document = pin.annotation_document()
        item = document.add("rectangle", QRectF(50, 60, 100, 80), QColor("#ff0000"), width=10)
        before = document.rendered()
        pin.rotate_right()
        self.assertEqual(pin.rendered_image().toImage(),
                         before.transformed(QTransform().rotate(90)).toImage())
        self.assertEqual(item.pos(), QPointF(50, 60))
        item.setPos(80, 90)
        self.assertEqual(pin.rendered_image().toImage(),
                         document.rendered().transformed(QTransform().rotate(90)).toImage())

    def test_wheel_zoom_and_opacity_use_separate_modifiers(self):
        pin = self.controller.add_pin(self.image())
        point = QPointF(50, 50)
        event = QWheelEvent(point, QPointF(pin.mapToGlobal(QPoint(50, 50))), QPoint(),
                            QPoint(0, 120), Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(pin, event)
        self.assertAlmostEqual(pin._zoom_target, 1.12)
        self.assertAlmostEqual(pin.scale, 1.0)
        pin.zoom_animation.setCurrentTime(pin.zoom_animation.duration())
        self.assertAlmostEqual(pin.scale, 1.12)
        event = QWheelEvent(point, point, QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.ControlModifier, Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(pin, event)
        self.assertAlmostEqual(pin.windowOpacity(), .95, delta=.01)
        self.assertAlmostEqual(pin.scale, 1.12)

    def test_hide_restore_and_close_release_registry(self):
        first = self.controller.add_pin(self.image())
        second = self.controller.add_pin(self.image())
        self.controller.toggle_pins()
        self.assertTrue(self.controller.hidden)
        self.assertFalse(first.isVisible())
        self.assertFalse(second.isVisible())
        shelf = next(iter(self.controller.shelves.values()))
        self.assertFalse(shelf.isVisible())
        self.controller.toggle_pins()
        self.assertTrue(shelf.isVisible())
        self.assertFalse(first.isVisible())
        first.discard()
        self.assertEqual(self.controller.pins, [second])
        second.discard()
        self.assertEqual(self.controller.pins, [])
        self.assertFalse(self.controller.window.toggle_button.isEnabled())

    def test_hover_center_close_button_hides_all_without_deleting(self):
        first = self.controller.add_pin(self.image())
        second = self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        shelf.hide_button.hide()
        _, transform, rect, _, _ = next(shelf.cards())
        point = transform.map(rect.center())
        QApplication.sendEvent(shelf, QMouseEvent(QEvent.Type.MouseMove, point, QPointF(shelf.mapToGlobal(point.toPoint())),
                                                Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
        self.assertTrue(shelf.hide_button.isVisible())
        self.assertAlmostEqual(shelf.hide_button.geometry().center().x(), shelf.width() / 2, delta=1)
        self.assertEqual(shelf.hide_button.width(), shelf.hide_button.height())
        self.assertEqual(shelf.hide_button.y(), 4)
        self.assertFalse(shelf.hide_button.mask().contains(QPoint(0, 0)))
        self.assertTrue(shelf.input_region().contains(shelf.hide_button.geometry().center()))
        self.assertFalse(shelf.input_region().contains(QPoint(shelf.width() - 20, 190)))
        QTest.mouseClick(shelf.hide_button, Qt.MouseButton.LeftButton)
        self.assertTrue(self.controller.hidden)
        self.assertFalse(shelf.isVisible())
        self.assertEqual(self.controller.pins, [first, second])
        self.controller.toggle_pins()
        self.assertFalse(self.controller.hidden)
        self.assertTrue(shelf.isVisible())
        self.assertFalse(shelf.hide_button.isVisible())

    def test_hover_close_button_waits_for_crossing_transparent_gap(self):
        self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        shelf.show_hide_control()
        QApplication.sendEvent(shelf, QEvent(QEvent.Type.Leave))
        self.assertTrue(shelf.hide_button.isVisible())
        self.assertTrue(shelf.control_timer.isActive())
        with patch.object(shelf, "underMouse", return_value=False), patch.object(shelf.hide_button, "underMouse", return_value=False):
            shelf.hide_control_if_outside()
        self.assertFalse(shelf.hide_button.isVisible())

    def test_new_pin_restores_hidden_group(self):
        first = self.controller.add_pin(self.image())
        self.controller.toggle_pins()
        second = self.controller.add_pin(self.image())
        self.assertFalse(self.controller.hidden)
        self.assertTrue(next(iter(self.controller.shelves.values())).isVisible())
        self.assertFalse(first.isVisible())
        self.assertFalse(second.isVisible())

    def test_thumbnail_click_opens_preview_and_escape_preserves_thumbnail(self):
        pin = self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        self.assertFalse(pin.isVisible())
        _, transform, rect, _, _ = next(shelf.cards())
        QTest.mouseClick(shelf, Qt.MouseButton.LeftButton, pos=transform.map(rect.center()).toPoint())
        self.assertTrue(pin.isVisible())
        QTest.keyClick(pin, Qt.Key.Key_Escape)
        self.assertFalse(pin.isVisible())
        self.assertIn(pin, self.controller.pins)
        self.assertIn(pin, shelf.pins)
        shelf.open_preview(pin)
        self.assertTrue(pin.isVisible())
        pin.discard()
        self.assertEqual(shelf.pins, [])
        self.assertFalse(shelf.isVisible())

    def test_thumbnails_follow_capture_order_from_left_to_right(self):
        first = self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        self.assertAlmostEqual(next(shelf.cards())[3], shelf.width() / 2)
        second = self.controller.add_pin(self.image())
        third = self.controller.add_pin(self.image())
        centers = {pin: cx for pin, _, _, cx, _ in shelf.cards()}
        self.assertGreater(centers[second], centers[first])
        self.assertGreater(centers[third], centers[second])
        self.assertAlmostEqual((centers[first] + centers[third]) / 2, shelf.width() / 2)
        self.assertEqual(len(list(shelf.cards())), 3)
        self.assertLess(shelf.MIN_SPACING, shelf.CARD_WIDTH)

    def test_normal_layout_stays_centered_and_non_overlapping_until_full_width(self):
        self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        left, right = shelf.placement_bounds()
        normal_count = int((right - left) / shelf.NORMAL_SPACING) + 1
        for count in range(1, normal_count + 1):
            if count > 1:
                self.controller.add_pin(self.image())
            centers = sorted(card[3] for card in shelf.cards())
            self.assertAlmostEqual((centers[0] + centers[-1]) / 2, shelf.width() / 2)
            self.assertAlmostEqual(shelf.spacing, shelf.NORMAL_SPACING)
            self.assertEqual(shelf.pins, sorted(shelf.pins, key=shelf.layout_centers().get))
            for first, second in zip(centers, centers[1:]):
                self.assertAlmostEqual(second - first, shelf.NORMAL_SPACING)
                self.assertGreater(second - first, shelf.CARD_WIDTH)

    def test_layout_compresses_only_after_normal_width_is_exceeded(self):
        oldest = self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        left, right = shelf.placement_bounds()
        normal_count = int((right - left) / shelf.NORMAL_SPACING) + 1
        for _ in range(normal_count):
            self.controller.add_pin(self.image())
        self.assertEqual(len(shelf.pins), normal_count + 1)
        self.assertIn(oldest, self.controller.pins)
        self.assertLess(shelf.spacing, shelf.NORMAL_SPACING)
        self.assertGreater(shelf.spacing, shelf.MIN_SPACING)
        self.assertAlmostEqual(shelf.spacing, (right - left) / normal_count)
        self.assertEqual(shelf.pins, sorted(shelf.pins, key=shelf.layout_centers().get))
        self.assertFalse(shelf.notice_timer.isActive())
        for _ in range(shelf.capacity - len(shelf.pins)):
            self.controller.add_pin(self.image())
        self.assertIn(oldest, self.controller.pins)
        self.assertGreaterEqual(shelf.spacing, shelf.MIN_SPACING)
        self.assertLess((right - left) / shelf.capacity, shelf.MIN_SPACING)
        self.assertEqual(shelf.pins, sorted(shelf.pins, key=shelf.layout_centers().get))

    def test_removing_images_restores_normal_spacing(self):
        self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        left, right = shelf.placement_bounds()
        normal_count = int((right - left) / shelf.NORMAL_SPACING) + 1
        for _ in range(normal_count + 1):
            self.controller.add_pin(self.image())
        self.assertLess(shelf.spacing, shelf.NORMAL_SPACING)
        shelf.pins[-1].discard()
        shelf.pins[-1].discard()
        self.assertEqual(len(shelf.pins), normal_count)
        self.assertAlmostEqual(shelf.spacing, shelf.NORMAL_SPACING)
        centers = sorted(card[3] for card in shelf.cards())
        self.assertAlmostEqual((centers[0] + centers[-1]) / 2, shelf.width() / 2)

    def test_drag_release_restores_toolbar_without_reentering(self):
        pin = self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        shelf.open_preview(pin)
        pin.show_toolbar()
        self.assertTrue(pin.toolbar.isVisible())
        point = QPointF(100, 150)
        initial = pin.pos()
        press_global = QPointF(pin.mapToGlobal(point.toPoint()))
        QApplication.sendEvent(pin, QMouseEvent(QEvent.Type.MouseButtonPress, point, press_global,
                                                Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                                Qt.KeyboardModifier.NoModifier))
        self.assertFalse(pin.toolbar.isVisible())
        moved_global = press_global + QPointF(60, 35)
        QApplication.sendEvent(pin, QMouseEvent(QEvent.Type.MouseMove, point, moved_global,
                                                Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                                                Qt.KeyboardModifier.NoModifier))
        self.assertEqual(pin.pos(), initial + QPoint(60, 35))
        QApplication.sendEvent(pin, QMouseEvent(QEvent.Type.MouseButtonRelease, point, moved_global,
                                                Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
                                                Qt.KeyboardModifier.NoModifier))
        self.assertTrue(pin.toolbar.isVisible())

    def test_zoom_has_intermediate_frames_and_accumulates_wheel_input(self):
        pin = self.controller.add_pin(self.image())
        anchor = pin.pos() + QPoint(100, 80)
        original = pin.source.toImage()
        pin.smooth_zoom(1, anchor)
        pin.zoom_animation.setCurrentTime(60)
        self.assertGreater(pin.scale, 1)
        self.assertLess(pin.scale, 1.12)
        middle = pin.scale
        pin.smooth_zoom(1, anchor)
        self.assertAlmostEqual(pin.scale, middle)
        self.assertAlmostEqual(pin._zoom_target, 1.12 ** 2)
        pin.zoom_animation.setCurrentTime(pin.zoom_animation.duration())
        self.assertAlmostEqual(pin.scale, 1.12 ** 2)
        local = anchor - pin.pos()
        self.assertAlmostEqual(local.x() / pin.width(), 100 / 414, delta=.003)
        self.assertAlmostEqual(local.y() / pin.height(), 80 / 254, delta=.003)
        self.assertEqual(pin.source.toImage(), original)
        pin.reset_size()
        self.assertEqual(pin.zoom_animation.state(), QAbstractAnimation.State.Stopped)

    def test_full_screen_removes_oldest_without_confirmation_and_shows_notice(self):
        oldest = self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        for _ in range(shelf.capacity - 1):
            self.controller.add_pin(self.image())
        expected_next = shelf.pins[1]
        with patch.object(oldest, "confirm_discard", side_effect=AssertionError("automatic eviction must not ask")):
            newest = self.controller.add_pin(self.image())
        self.assertNotIn(oldest, self.controller.pins)
        self.assertIs(shelf.pins[0], expected_next)
        self.assertIs(shelf.pins[-1], newest)
        self.assertEqual(shelf.pins, sorted(shelf.pins, key=shelf.layout_centers().get))
        self.assertEqual(len(shelf.pins), shelf.capacity)
        self.assertEqual(len(list(shelf.cards())), shelf.capacity)
        self.assertEqual(shelf.notice.text(), "已删除最早的一个截图")
        self.assertTrue(shelf.notice_timer.isActive())
        self.assertIn("已删除最早的一个截图", self.controller.window.status.text())
        centers = sorted(card[3] for card in shelf.cards())
        left, right = shelf.placement_bounds()
        self.assertGreaterEqual(centers[0], left)
        self.assertLessEqual(centers[-1], right)
        for first, second in zip(centers, centers[1:]):
            self.assertGreaterEqual(second - first, shelf.MIN_SPACING - .001)

    def test_breeze_accumulates_tiny_motion_and_always_repaints_rest(self):
        self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        with patch.object(shelf, "update") as update:
            for tick in range(1, 625):
                shelf.animate_breeze(tick / 625)
                wind = shelf.breeze_motion(), shelf.breeze_motion(math.pi / 2)
                for actual, painted in zip(wind, shelf._painted_wind):
                    self.assertLess(abs(actual - painted), .035)
            self.assertLess(update.call_count, 250)
            self.assertGreater(update.call_count, 50)
            update.reset_mock()
            shelf.animate_breeze(1)
            update.assert_called_once()
            self.assertEqual(shelf._painted_wind, (0, 0))

    def test_breeze_moves_rope_and_cards_then_rests_when_hidden(self):
        self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        shelf.animation.stop()
        shelf.swing = 0
        initial_y = shelf.rope_y(shelf.width() / 2)
        initial_card = next(shelf.cards())[1]
        self.assertTrue(shelf.breeze_timer.isActive())
        shelf.start_breeze()
        shelf.breeze_animation.setCurrentTime(1100)
        self.assertNotAlmostEqual(shelf.rope_y(shelf.width() / 2), initial_y)
        self.assertNotEqual(next(shelf.cards())[1], initial_card)
        self.assertEqual(shelf.rope_y(0), shelf.supports()[0].y())
        self.assertEqual(shelf.rope_y(shelf.width()), shelf.supports()[1].y())
        shelf.breeze_animation.setCurrentTime(shelf.breeze_animation.duration())
        self.assertAlmostEqual(shelf.rope_y(shelf.width() / 2), initial_y)
        self.assertTrue(shelf.breeze_timer.isActive())
        shelf.hide()
        self.assertFalse(shelf.breeze_timer.isActive())
        self.assertEqual(shelf.breeze_animation.state(), QAbstractAnimation.State.Stopped)
        self.assertEqual(shelf.breeze_phase, 0)

    def test_hover_switching_keeps_every_thumbnail_breeze_pose(self):
        for _ in range(3):
            self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        shelf.animation.stop()
        shelf.swing = 0
        shelf.start_breeze()
        shelf.breeze_animation.setCurrentTime(1100)
        expected = {pin: transform for pin, transform, *_ in shelf.cards()}
        for target in [*shelf.pins, *reversed(shelf.pins)]:
            transform = expected[target]
            point = transform.map(shelf.CLIP_ANCHOR)
            event = QMouseEvent(QEvent.Type.MouseMove, point, QPointF(shelf.mapToGlobal(point.toPoint())),
                                Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
                                Qt.KeyboardModifier.NoModifier)
            QApplication.sendEvent(shelf, event)
            self.assertIs(shelf.hovered, target)
            self.assertEqual(shelf.breeze_animation.state(), QAbstractAnimation.State.Running)
            self.assertEqual(shelf.breeze_animation.currentTime(), 1100)
            for pin, actual, *_ in shelf.cards():
                self.assertEqual(actual, expected[pin])
        QApplication.sendEvent(shelf, QEvent(QEvent.Type.Leave))
        for pin, actual, *_ in shelf.cards():
            self.assertEqual(actual, expected[pin])
        shelf.breeze_animation.setCurrentTime(1500)
        for pin, actual, *_ in shelf.cards():
            self.assertNotEqual(actual, expected[pin])

    def test_clip_ring_anchor_stays_on_rope_during_breeze_and_overlap(self):
        self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        for _ in range(shelf.capacity - 1):
            self.controller.add_pin(self.image())
        for phase in [0, .18, .35, .6, 1]:
            shelf.animate_breeze(phase)
            for _, transform, _, cx, y in shelf.cards():
                anchor = transform.map(shelf.CLIP_ANCHOR)
                self.assertAlmostEqual(anchor.x(), cx)
                self.assertAlmostEqual(anchor.y(), y)
                self.assertAlmostEqual(anchor.y(), shelf.rope_y(anchor.x()))

    def test_thumbnail_keeps_breeze_phase_after_resize_and_oldest_removal(self):
        oldest = self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        for _ in range(2):
            self.controller.add_pin(self.image())
        shelf.animation.stop()
        shelf.swing = 0
        shelf.animate_breeze(.33)
        target = shelf.pins[-1]
        before = next(card[1] for card in shelf.cards() if card[0] is target)
        shelf.resize(shelf.width() + shelf.MIN_SPACING, shelf.height())
        oldest.discard()
        after = next(card[1] for card in shelf.cards() if card[0] is target)
        self.assertAlmostEqual(before.m11(), after.m11())
        self.assertAlmostEqual(before.m12(), after.m12())

    def test_shelf_background_does_not_intercept_desktop(self):
        self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        _, transform, rect, _, _ = next(shelf.cards())
        self.assertTrue(shelf.input_region().contains(transform.map(rect.center()).toPoint()))
        self.assertFalse(shelf.input_region().contains(QPoint(shelf.width() - 20, 190)))

    def shelf_mouse(self, shelf, event_type, point):
        button = Qt.MouseButton.NoButton if event_type == QEvent.Type.MouseMove else Qt.MouseButton.LeftButton
        buttons = Qt.MouseButton.NoButton if event_type == QEvent.Type.MouseButtonRelease else Qt.MouseButton.LeftButton
        QApplication.sendEvent(shelf, QMouseEvent(event_type, point, QPointF(shelf.mapToGlobal(point.toPoint())),
                                                button, buttons, Qt.KeyboardModifier.NoModifier))

    def test_rope_has_visible_fixed_supports_at_top_edge(self):
        self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        left, right = shelf.supports()
        self.assertEqual(shelf.y(), shelf.target_screen.availableGeometry().top())
        self.assertEqual(shelf.rope_path().pointAtPercent(0), left)
        self.assertEqual(shelf.rope_path().pointAtPercent(1), right)
        for support in [left, right]:
            self.assertTrue(shelf.input_region().contains(support.toPoint()))
            rendered = shelf.grab().toImage()
            pixel = QPoint(round(support.x() * rendered.devicePixelRatio()), round(support.y() * rendered.devicePixelRatio()))
            self.assertGreater(rendered.pixelColor(pixel).alpha(), 0)

    def test_rope_pull_moves_cards_and_rebounds_without_deleting(self):
        pin = self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        shelf.animation.stop()
        shelf.swing = 0
        x = shelf.width() * .25
        start = QPointF(x, shelf.rope_y(x))
        self.assertIsNone(shelf.hit_pin(start))
        self.assertTrue(shelf.hit_rope(start))
        original_y = next(shelf.cards())[4]
        positions = dict(shelf.positions)
        QTest.mousePress(shelf, Qt.MouseButton.LeftButton, pos=start.toPoint())
        self.assertTrue(shelf._rope_dragging)
        end = start + QPointF(0, 90)
        QApplication.sendEvent(shelf, QMouseEvent(QEvent.Type.MouseMove, end,
                              QPointF(shelf.mapToGlobal(end.toPoint())), Qt.MouseButton.NoButton,
                              Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        for _ in range(100):
            shelf.step_rope(.01)
        self.assertGreater(shelf._rope_offset, 80)
        self.assertGreater(next(shelf.cards())[4], original_y + 30)
        for support in shelf.supports():
            self.assertAlmostEqual(shelf.rope_y(support.x()), support.y())
        for _, transform, _, cx, y in shelf.cards():
            self.assertAlmostEqual(transform.map(shelf.CLIP_ANCHOR).y(), shelf.rope_y(cx))
        self.assertTrue(shelf.grab().save(str(self.artifacts / "rope-pulled.png")))
        with patch.object(pin, "request_discard") as discard:
            QTest.mouseRelease(shelf, Qt.MouseButton.LeftButton, pos=end.toPoint())
            self.assertFalse(shelf._rope_dragging)
            released = shelf._rope_offset
            shelf.step_rope(.01)
            self.assertGreater(shelf._rope_offset, released - 3)
            offsets = []
            for _ in range(600):
                shelf.step_rope(.01)
                offsets.append(shelf._rope_offset)
            self.assertLess(min(offsets), -5)
            self.assertEqual(shelf._rope_offset, 0)
            self.assertEqual(shelf._rope_velocity, 0)
            self.assertFalse(shelf.rope_timer.isActive())
            self.assertEqual(shelf.height(), 200)
            discard.assert_not_called()
        self.assertEqual(shelf.positions, positions)
        self.assertIn(pin, self.controller.pins)
        self.assertFalse(pin.isVisible())

    def test_hide_stops_rope_spring_and_restores_normal_height(self):
        self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        point = QPointF(shelf.width() * .25, shelf.rope_y(shelf.width() * .25))
        QTest.mousePress(shelf, Qt.MouseButton.LeftButton, pos=point.toPoint())
        self.assertTrue(shelf.rope_timer.isActive())
        shelf._rope_target = 100
        shelf.step_rope(.1)
        shelf.hide()
        self.assertFalse(shelf.rope_timer.isActive())
        self.assertFalse(shelf._rope_dragging)
        self.assertEqual(shelf._rope_offset, 0)
        self.assertEqual(shelf._rope_velocity, 0)
        self.assertEqual(shelf.height(), 200)

    def test_rope_bends_smoothly_down_at_grabbed_point(self):
        self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        left, right = shelf.supports()
        span = right.x() - left.x()
        for anchor in [.2, .7]:
            with self.subTest(anchor=anchor):
                shelf._rope_anchor = anchor
                shelf._rope_offset = 80
                x = left.x() + anchor * span
                depth = shelf.rope_y(x)
                self.assertGreater(depth, shelf.rope_y(x - 30))
                self.assertGreater(depth, shelf.rope_y(x + 30))
                self.assertAlmostEqual(depth - shelf.rope_y(x - 1), 0, delta=.01)
                self.assertAlmostEqual(shelf.rope_y(x + 1) - depth, 0, delta=.01)
                midpoint = (left.x() + x) / 2
                self.assertGreater(shelf.rope_y(midpoint), (left.y() + depth) / 2 + 10)
                self.assertAlmostEqual(shelf.rope_y(left.x()), left.y())
                self.assertAlmostEqual(shelf.rope_y(right.x()), right.y())
        shelf._rope_offset = 0
        self.assertAlmostEqual(shelf.rope_y((left.x() + right.x()) / 2), left.y() + 40)

    def test_regrab_during_rebound_immediately_updates_bend_origin(self):
        self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        left, right = shelf.supports()
        span = right.x() - left.x()
        first_x = left.x() + span * .2
        first = QPointF(first_x, shelf.rope_y(first_x))
        self.shelf_mouse(shelf, QEvent.Type.MouseButtonPress, first)
        self.shelf_mouse(shelf, QEvent.Type.MouseMove, first + QPointF(0, 80))
        for _ in range(100):
            shelf.step_rope(.01)
        self.shelf_mouse(shelf, QEvent.Type.MouseButtonRelease, first + QPointF(0, 80))
        shelf.step_rope(.03)
        self.assertTrue(shelf.rope_timer.isActive())
        second_x = left.x() + span * .75
        second = QPointF(second_x, shelf.rope_y(second_x))
        self.assertIsNone(shelf.hit_pin(second))
        previous_y = shelf.rope_y(second_x)
        self.shelf_mouse(shelf, QEvent.Type.MouseButtonPress, second)
        self.assertTrue(shelf._rope_dragging)
        self.assertAlmostEqual(shelf._rope_anchor, .75)
        self.assertAlmostEqual(shelf.rope_y(second_x), previous_y, delta=.01)
        self.shelf_mouse(shelf, QEvent.Type.MouseMove, second + QPointF(0, 60))
        for _ in range(100):
            shelf.step_rope(.01)
        self.assertGreater(shelf.rope_y(second_x), shelf.rope_y(first_x) + 10)
        self.assertGreater(shelf.rope_y(second_x), shelf.rope_y(second_x - 30))
        self.assertGreater(shelf.rope_y(second_x), shelf.rope_y(second_x + 30))
        self.shelf_mouse(shelf, QEvent.Type.MouseButtonRelease, second + QPointF(0, 60))

    def test_pulled_rope_bend_tracks_horizontal_pointer_movement(self):
        self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        left, right = shelf.supports()
        span = right.x() - left.x()
        start = QPointF(left.x() + span * .2, shelf.rope_y(left.x() + span * .2))
        self.shelf_mouse(shelf, QEvent.Type.MouseButtonPress, start)
        self.shelf_mouse(shelf, QEvent.Type.MouseMove, start + QPointF(0, 80))
        for _ in range(100):
            shelf.step_rope(.01)
        for anchor in [.3, .65, .8, .4]:
            with self.subTest(anchor=anchor):
                point = QPointF(left.x() + span * anchor, 125)
                self.shelf_mouse(shelf, QEvent.Type.MouseMove, point)
                self.assertAlmostEqual(shelf._rope_anchor, anchor)
                for _ in range(80):
                    shelf.step_rope(.01)
                self.assertAlmostEqual(shelf.rope_y(point.x()), point.y(), delta=1)
                self.assertGreater(shelf.rope_y(point.x()), shelf.rope_y(point.x() - 30))
                self.assertGreater(shelf.rope_y(point.x()), shelf.rope_y(point.x() + 30))
                for support in shelf.supports():
                    self.assertAlmostEqual(shelf.rope_y(support.x()), support.y())
        self.shelf_mouse(shelf, QEvent.Type.MouseButtonRelease, point)

    def test_horizontal_thumbnail_drag_changes_position_without_opening_preview(self):
        pin = self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        _, transform, rect, before_x, _ = next(shelf.cards())
        before_position = shelf.positions[pin]
        start = transform.map(rect.center())
        self.shelf_mouse(shelf, QEvent.Type.MouseButtonPress, start)
        self.shelf_mouse(shelf, QEvent.Type.MouseMove, start + QPointF(100, 0))
        self.shelf_mouse(shelf, QEvent.Type.MouseButtonRelease, start + QPointF(100, 0))
        _, transform, _, after_x, y = next(shelf.cards())
        self.assertAlmostEqual(after_x - before_x, 100)
        self.assertAlmostEqual(transform.map(shelf.CLIP_ANCHOR).y(), shelf.rope_y(after_x))
        self.assertIn(pin, shelf.positions)
        self.assertFalse(pin.isVisible())
        self.assertTrue(shelf.rope_timer.isActive())
        for _ in range(600):
            shelf.step_rope(.01)
        self.assertEqual(shelf.height(), 200)
        shelf.hide()
        shelf.show()
        self.assertAlmostEqual(next(shelf.cards())[3], after_x)

    def test_downward_drag_cancel_restores_position_and_never_opens_preview(self):
        pin = self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        _, transform, rect, before_x, _ = next(shelf.cards())
        before_position = shelf.positions[pin]
        start = transform.map(rect.center())
        end = start + QPointF(35, shelf.DELETE_DISTANCE + 10)
        self.shelf_mouse(shelf, QEvent.Type.MouseButtonPress, start)
        self.shelf_mouse(shelf, QEvent.Type.MouseMove, end)
        self.assertTrue(shelf._dragging)
        self.assertGreaterEqual(shelf._drag_drop, shelf.DELETE_DISTANCE)
        self.assertGreater(shelf.height(), 200)
        with patch.object(pin, "confirm_discard", return_value=False) as question:
            self.shelf_mouse(shelf, QEvent.Type.MouseButtonRelease, end)
            question.assert_called_once()
        self.assertIn(pin, self.controller.pins)
        self.assertEqual(shelf.positions[pin], before_position)
        self.assertAlmostEqual(next(shelf.cards())[3], before_x)
        self.assertFalse(pin.isVisible())
        self.assertTrue(shelf.rope_timer.isActive())
        for _ in range(600):
            shelf.step_rope(.01)
        self.assertEqual(shelf.height(), 200)

    def test_thumbnail_horizontal_and_downward_drag_pull_rope_at_clip(self):
        pin = self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        _, transform, rect, _, original_y = next(shelf.cards())
        start = transform.map(rect.center())
        self.shelf_mouse(shelf, QEvent.Type.MouseButtonPress, start)
        for delta in [QPointF(120, 0), QPointF(-100, 40)]:
            self.shelf_mouse(shelf, QEvent.Type.MouseMove, start + delta)
            self.assertTrue(shelf._pin_tethered)
            self.assertFalse(shelf._pin_detached)
            _, transform, _, x, y = next(shelf.cards())
            self.assertGreater(y, original_y + delta.y() + 8)
            self.assertAlmostEqual(transform.map(shelf.CLIP_ANCHOR).y(), shelf.rope_y(x))
            left, right = shelf.supports()
            self.assertAlmostEqual(shelf._rope_anchor, (x - left.x()) / (right.x() - left.x()))
            self.assertAlmostEqual(shelf.rope_y(left.x()), left.y())
            self.assertAlmostEqual(shelf.rope_y(right.x()), right.y())
        self.assertTrue(shelf.grab().save(str(self.artifacts / "thumbnail-pulls-rope.png")))
        self.shelf_mouse(shelf, QEvent.Type.MouseButtonRelease, start + delta)
        self.assertFalse(shelf._pin_tethered)
        self.assertTrue(shelf.rope_timer.isActive())
        self.assertIn(pin, self.controller.pins)

    def test_thumbnail_drag_hint_is_top_white_text_with_shadow_without_background(self):
        pin = self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        _, transform, rect, _, _ = next(shelf.cards())
        start = transform.map(rect.center())
        self.shelf_mouse(shelf, QEvent.Type.MouseButtonPress, start)
        end = start + QPointF(30, 30)
        self.shelf_mouse(shelf, QEvent.Type.MouseMove, end)
        self.assertEqual(shelf.drag_hint_text(), "向下继续拖动后删除，或左右移动位置")
        bounds = shelf.drag_hint_path().boundingRect()
        self.assertLess(bounds.bottom(), 40)
        self.assertAlmostEqual(bounds.center().x(), shelf.width() / 2, delta=3)
        self.assertTrue(shelf.drag_hint.isVisible())
        self.assertTrue(shelf.drag_hint.windowFlags() & Qt.WindowType.WindowTransparentForInput)
        self.assertTrue(shelf.drag_hint.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        grabbed = shelf.drag_hint.grab()
        rendered = grabbed.toImage()
        box = rendered.rect()
        white, shadow, transparent = 0, 0, 0
        for y in range(box.top(), box.y() + box.height()):
            for x in range(box.left(), box.x() + box.width()):
                color = rendered.pixelColor(x, y)
                if color.alpha() == 0:
                    transparent += 1
                elif color.red() > 245 and color.green() > 245 and color.blue() > 245:
                    white += 1
                elif color.red() < 20 and color.green() < 20 and color.blue() < 20:
                    shadow += 1
        self.assertGreater(white, 20)
        self.assertGreater(shadow, 20)
        self.assertGreater(transparent, box.width() * box.height() * .15)
        self.assertFalse(shelf.input_region().contains(QPoint(round(bounds.left() - 5), round(bounds.top() - 5))))
        for background in ["white", "#18212d"]:
            sample = QPixmap(shelf.drag_hint.size())
            sample.fill(QColor(background))
            painter = QPainter(sample)
            painter.drawPixmap(0, 0, grabbed)
            painter.end()
            name = "white" if background == "white" else "dark"
            self.assertTrue(sample.save(str(self.artifacts / f"drag-hint-on-{name}.png")))
        end = start + QPointF(30, shelf.DELETE_DISTANCE + 10)
        self.shelf_mouse(shelf, QEvent.Type.MouseMove, end)
        self.assertEqual(shelf.drag_hint_text(), "松开鼠标后确认删除")
        with patch.object(pin, "confirm_discard", return_value=False):
            self.shelf_mouse(shelf, QEvent.Type.MouseButtonRelease, end)
        self.assertFalse(shelf._dragging)
        self.assertFalse(shelf.drag_hint.isVisible())
        self.assertIn(pin, self.controller.pins)

    def test_drag_hint_cache_stays_stable_and_outside_dynamic_mask(self):
        self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        shelf.animation.stop()
        _, transform, rect, _, _ = next(shelf.cards())
        start = transform.map(rect.center())
        self.shelf_mouse(shelf, QEvent.Type.MouseButtonPress, start)
        self.shelf_mouse(shelf, QEvent.Type.MouseMove, start + QPointF(0, 30))
        artwork = shelf.drag_hint_artwork()
        hint_geometry = shelf.drag_hint.geometry()
        image_key = shelf.drag_hint.image.cacheKey()
        with patch.object(shelf.drag_hint, "setGeometry", wraps=shelf.drag_hint.setGeometry) as move_hint, \
             patch.object(shelf.drag_hint, "update", wraps=shelf.drag_hint.update) as repaint_hint:
            for index in range(15):
                self.shelf_mouse(shelf, QEvent.Type.MouseMove, start + QPointF(index, 30 + index))
                self.app.processEvents()
                self.assertTrue(shelf.drag_hint.isVisible())
                self.assertIs(shelf.drag_hint_artwork(), artwork)
                self.assertEqual(shelf.drag_hint.image.cacheKey(), image_key)
                self.assertEqual(shelf.drag_hint.geometry(), hint_geometry)
            move_hint.assert_not_called()
            repaint_hint.assert_not_called()
        with patch.object(shelf, "setMask", wraps=shelf.setMask) as set_mask:
            shelf.rebuild_mask()
            shelf.rebuild_mask()
            set_mask.assert_not_called()
        self.assertLessEqual(shelf.height(), 400)
        self.assertFalse(shelf.input_region().contains(artwork[2].center()))
        self.shelf_mouse(shelf, QEvent.Type.MouseMove, start + QPointF(0, 90))
        self.assertEqual(len(shelf._hint_cache), 2)
        self.assertNotEqual(shelf.drag_hint.image.cacheKey(), image_key)
        shelf.hide()
        self.assertFalse(shelf.drag_hint.isVisible())

    def test_stationary_tether_does_not_rebuild_or_repaint_surface(self):
        self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        _, transform, rect, _, _ = next(shelf.cards())
        start = transform.map(rect.center())
        self.shelf_mouse(shelf, QEvent.Type.MouseButtonPress, start)
        self.shelf_mouse(shelf, QEvent.Type.MouseMove, start + QPointF(0, 35))
        self.assertTrue(shelf._pin_tethered)
        with patch.object(shelf, "rebuild_mask", wraps=shelf.rebuild_mask) as mask, \
             patch.object(shelf, "update", wraps=shelf.update) as redraw:
            for _ in range(60):
                shelf.step_rope(.016)
            mask.assert_not_called()
            redraw.assert_not_called()

    def test_rope_curve_cache_reuses_geometry_until_motion_changes(self):
        self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        shelf._rope_offset = 3.123
        with patch.object(shelf, "rope_y", wraps=shelf.rope_y) as sample:
            original = shelf.rope_path()
            calls = sample.call_count
            self.assertGreater(calls, 0)
            for _ in range(10):
                self.assertIs(shelf.rope_path(), original)
            self.assertEqual(sample.call_count, calls)
            shelf._rope_offset += 1
            self.assertIsNot(shelf.rope_path(), original)
            self.assertGreater(sample.call_count, calls)

    def test_native_drag_clears_old_thumbnail_and_rope_pixels(self):
        if self.app.platformName() != "windows":
            self.skipTest("Requires Windows desktop composition")
        screen = self.app.primaryScreen()
        area = screen.availableGeometry()
        backdrop = QWidget(None, Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.FramelessWindowHint)
        backdrop.setStyleSheet("background: #e6f0c3;")
        backdrop.setGeometry(area.x(), area.y(), area.width(), 400)
        backdrop.show()
        backdrop.raise_()
        try:
            self.controller.add_pin(self.image())
            shelf = next(iter(self.controller.shelves.values()))
            shelf.animation.stop()
            shelf.breeze_timer.stop()
            shelf.swing = 0
            shelf.rebuild_mask()
            shelf.raise_()
            shelf.update()
            QTest.qWait(80)
            _, transform, rect, _, _ = next(shelf.cards())
            start = transform.map(rect.center())
            self.shelf_mouse(shelf, QEvent.Type.MouseButtonPress, start)
            background = QColor("#e6f0c3")
            for dx in (320, 300, 280, -320, -300, -280, 300, -300):
                previous = next(shelf.cards())
                old_card = previous[1].map(previous[2].center()).toPoint()
                x = shelf.width() * .25
                old_rope = QPoint(round(x), round(shelf.rope_y(x)))
                self.shelf_mouse(shelf, QEvent.Type.MouseMove, start + QPointF(dx, 35))
                QTest.qWait(40)
                # Only inspect the strip fully covered by our opaque test backdrop.
                frame = screen.grabWindow(0, 0, area.y() - screen.geometry().y(), area.width(), 400).toImage()
                sx, sy = frame.width() / area.width(), frame.height() / 400
                if shelf.hit_pin(QPointF(old_card)) is None and not shelf.hit_rope(QPointF(old_card)):
                    self.assertEqual(frame.pixelColor(round(old_card.x() * sx), round(old_card.y() * sy)), background)
                if not shelf.hit_rope(QPointF(old_rope)) and shelf.hit_pin(QPointF(old_rope)) is None:
                    self.assertEqual(frame.pixelColor(round(old_rope.x() * sx), round(old_rope.y() * sy)), background)
                clean = shelf.grab().toImage()
                # Also inspect transparent parts of overlapping old/new poses, away from antialiased edges.
                for y in range(round(60 * sy), min(round(300 * sy), clean.height() - 3), 12):
                    for x in range(3, min(frame.width(), clean.width()) - 3, 12):
                        if all(clean.pixelColor(x + ox, y + oy).alpha() == 0
                               for ox, oy in [(0, 0), (-2, -2), (2, -2), (-2, 2), (2, 2)]):
                            self.assertEqual(frame.pixelColor(x, y), background)
            self.shelf_mouse(shelf, QEvent.Type.MouseButtonRelease, start + QPointF(-300, 35))
        finally:
            backdrop.close()
            backdrop.deleteLater()

    def test_reused_paint_surface_erases_previous_frame_pixels(self):
        self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        shelf.animation.stop()
        canvas = QImage(shelf.size(), QImage.Format.Format_ARGB32_Premultiplied)
        canvas.fill(QColor("#f024b8"))

        def painter_on_reused_surface(widget):
            return QPainter(canvas)

        painter_on_reused_surface.RenderHint = QPainter.RenderHint
        painter_on_reused_surface.CompositionMode = QPainter.CompositionMode
        with patch("capturew.shelf.QPainter", new=painter_on_reused_surface):
            shelf.paintEvent(QPaintEvent(shelf.rect()))
        self.assertEqual(canvas.pixelColor(20, 180).alpha(), 0)
        self.assertEqual(canvas.pixelColor(shelf.width() - 20, 180).alpha(), 0)
        self.assertGreater(canvas.pixelColor(round(shelf.width() / 2), 110).alpha(), 0)

    def test_native_alpha_hit_testing_keeps_desktop_clickable_during_drag(self):
        if self.app.platformName() != "windows":
            self.skipTest("Requires Windows layered-window hit testing")
        import ctypes
        from ctypes import wintypes
        area = self.app.primaryScreen().availableGeometry()
        backdrop = QWidget(None, Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.FramelessWindowHint)
        backdrop.setGeometry(area.x(), area.y(), area.width(), 400)
        backdrop.setStyleSheet("background: #e6f0c3;")
        backdrop.show()
        backdrop.raise_()
        try:
            self.controller.add_pin(self.image())
            shelf = next(iter(self.controller.shelves.values()))
            shelf.animation.stop()
            shelf.breeze_timer.stop()
            shelf.raise_()
            shelf.rebuild_mask()
            shelf.update()
            QTest.qWait(60)
            self.assertTrue(shelf.mask().isEmpty())
            user32 = ctypes.WinDLL("user32")
            user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
            user32.WindowFromPoint.argtypes = [wintypes.POINT]
            user32.WindowFromPoint.restype = wintypes.HWND
            user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
            user32.GetAncestor.restype = wintypes.HWND
            native = wintypes.RECT()
            self.assertTrue(user32.GetWindowRect(int(shelf.winId()), ctypes.byref(native)))
            ratio = shelf.devicePixelRatioF()

            def window_at(point):
                hit = user32.WindowFromPoint(wintypes.POINT(native.left + round(point.x() * ratio),
                                                           native.top + round(point.y() * ratio)))
                return user32.GetAncestor(hit, 2)

            card = next(shelf.cards())
            start = card[1].map(card[2].center())
            self.assertEqual(window_at(start), int(shelf.winId()))
            self.assertEqual(window_at(QPointF(60, 180)), int(backdrop.winId()))
            rope_x = shelf.width() * .25
            self.assertEqual(window_at(QPointF(rope_x, shelf.rope_y(rope_x) + 4)), int(shelf.winId()))
            self.shelf_mouse(shelf, QEvent.Type.MouseButtonPress, start)
            with patch.object(shelf, "setMask", wraps=shelf.setMask) as native_mask:
                for dx in (340, -340, 300, -300, 320, -320):
                    old = next(shelf.cards())
                    old_center = old[1].map(old[2].center())
                    self.shelf_mouse(shelf, QEvent.Type.MouseMove, start + QPointF(dx, 35))
                    self.app.processEvents()
                    self.assertEqual(window_at(old_center), int(backdrop.winId()))
                    current = next(shelf.cards())
                    self.assertEqual(window_at(current[1].map(current[2].center())), int(shelf.winId()))
                native_mask.assert_not_called()
            self.shelf_mouse(shelf, QEvent.Type.MouseButtonRelease, start + QPointF(-320, 35))
        finally:
            backdrop.close()
            backdrop.deleteLater()

    def test_drag_surface_expands_in_chunks_instead_of_covering_desktop(self):
        pin = self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        _, transform, rect, _, _ = next(shelf.cards())
        start = transform.map(rect.center())
        self.shelf_mouse(shelf, QEvent.Type.MouseButtonPress, start)
        for drop in (30, 50, 90, 120):
            self.shelf_mouse(shelf, QEvent.Type.MouseMove, start + QPointF(0, drop))
            self.assertLessEqual(shelf.height(), 400)
        end = start + QPointF(0, 500)
        self.shelf_mouse(shelf, QEvent.Type.MouseMove, end)
        self.assertGreaterEqual(shelf.height(), min(600, shelf.target_screen.availableGeometry().height()))
        with patch.object(pin, "confirm_discard", return_value=False):
            self.shelf_mouse(shelf, QEvent.Type.MouseButtonRelease, end)
        for _ in range(600):
            shelf.step_rope(.01)
        self.assertEqual(shelf.height(), 200)

    def test_detaching_thumbnail_rebounds_rope_before_mouse_release(self):
        pin = self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        _, transform, rect, _, _ = next(shelf.cards())
        start = transform.map(rect.center())
        source = pin.source.toImage().copy()
        self.shelf_mouse(shelf, QEvent.Type.MouseButtonPress, start)
        end = start + QPointF(40, 100)
        with patch.object(pin, "confirm_discard", return_value=False) as question:
            self.shelf_mouse(shelf, QEvent.Type.MouseMove, end)
            self.assertTrue(shelf._pin_detached)
            self.assertFalse(shelf._pin_tethered)
            self.assertTrue(shelf.rope_timer.isActive())
            card_y = next(shelf.cards())[4]
            offsets = []
            for _ in range(80):
                shelf.step_rope(.01)
                offsets.append(shelf._rope_offset)
            self.assertLess(min(offsets), -5)
            self.assertAlmostEqual(next(shelf.cards())[4], card_y)
            self.assertGreater(card_y, shelf.rope_y(next(shelf.cards())[3]) + 25)
            question.assert_not_called()
            self.assertIn(pin, self.controller.pins)
            self.shelf_mouse(shelf, QEvent.Type.MouseButtonRelease, end)
            question.assert_called_once()
        self.assertIn(pin, self.controller.pins)
        self.assertEqual(pin.source.toImage(), source)

    def test_handle_spacing_is_preserved_when_dragging_overlapping_thumbnails(self):
        pins = [self.controller.add_pin(self.image()) for _ in range(5)]
        shelf = next(iter(self.controller.shelves.values()))
        target = pins[0]
        transform = next(card[1] for card in shelf.cards() if card[0] is target)
        start = transform.map(shelf.CLIP_ANCHOR)
        self.shelf_mouse(shelf, QEvent.Type.MouseButtonPress, start)
        for shift in [48, 110, -90, 500, -500]:
            self.shelf_mouse(shelf, QEvent.Type.MouseMove, start + QPointF(shift, 0))
            centers = sorted(card[3] for card in shelf.cards())
            left, right = shelf.placement_bounds()
            self.assertGreaterEqual(centers[0], left - .001)
            self.assertLessEqual(centers[-1], right + .001)
            for first, second in zip(centers, centers[1:]):
                self.assertGreaterEqual(second - first, shelf.MIN_SPACING - .001)
        self.shelf_mouse(shelf, QEvent.Type.MouseButtonRelease, start + QPointF(-500, 0))
        self.assertEqual(len(shelf.pins), 5)
        self.assertFalse(target.isVisible())

    def test_downward_drag_deletes_only_after_confirmation(self):
        pin = self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        _, transform, rect, _, _ = next(shelf.cards())
        start = transform.map(rect.center())
        end = start + QPointF(0, shelf.DELETE_DISTANCE + 10)
        self.shelf_mouse(shelf, QEvent.Type.MouseButtonPress, start)
        self.shelf_mouse(shelf, QEvent.Type.MouseMove, end)
        self.assertIn(pin, self.controller.pins)
        with patch.object(pin, "confirm_discard", return_value=True) as question:
            self.shelf_mouse(shelf, QEvent.Type.MouseButtonRelease, end)
            question.assert_called_once()
        self.assertNotIn(pin, self.controller.pins)
        self.assertFalse(shelf.isVisible())

    def test_hover_delete_button_confirms_and_cancels_without_opening_preview(self):
        pin = self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        _, transform, rect, _, _ = next(shelf.cards())
        center = transform.map(rect.center())
        QApplication.sendEvent(shelf, QMouseEvent(QEvent.Type.MouseMove, center, QPointF(shelf.mapToGlobal(center.toPoint())),
                                                Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
        self.assertIs(shelf.hovered, pin)
        button = transform.map(shelf.delete_button_rect(rect).center())
        self.assertTrue(shelf.hit_delete(pin, button))
        with patch.object(pin, "confirm_discard", return_value=False) as question:
            self.shelf_mouse(shelf, QEvent.Type.MouseButtonPress, button)
            self.shelf_mouse(shelf, QEvent.Type.MouseButtonRelease, button)
            question.assert_called_once()
        self.assertIn(pin, shelf.pins)
        self.assertFalse(pin.isVisible())
        with patch.object(pin, "confirm_discard", return_value=True):
            self.shelf_mouse(shelf, QEvent.Type.MouseButtonPress, button)
            self.shelf_mouse(shelf, QEvent.Type.MouseButtonRelease, button)
        self.assertNotIn(pin, shelf.pins)

    def test_breeze_eases_in_and_damps_to_zero_velocity(self):
        self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        epsilon = .0001
        for offset in [0, .4, 1.2]:
            shelf.breeze_phase = 0
            first = shelf.breeze_motion(offset)
            shelf.breeze_phase = epsilon
            self.assertLess(abs((shelf.breeze_motion(offset) - first) / epsilon), .001)
            shelf.breeze_phase = 1
            final = shelf.breeze_motion(offset)
            self.assertAlmostEqual(first, 0)
            self.assertAlmostEqual(final, 0)
            shelf.breeze_phase = 1 - epsilon
            self.assertLess(abs((final - shelf.breeze_motion(offset)) / epsilon), .001)
        shelf.breeze_phase = .1
        starting = abs(shelf.breeze_motion())
        shelf.breeze_phase = .3
        strongest = abs(shelf.breeze_motion())
        shelf.breeze_phase = .9
        settling = abs(shelf.breeze_motion())
        self.assertLess(starting, strongest * .5)
        self.assertLess(settling, strongest * .01)

    def test_delete_dialog_defaults_to_cancel_and_keeps_screenshot(self):
        pin = self.controller.add_pin(self.image())
        observed = []

        def cancel_dialog():
            dialog = self.app.activeModalWidget()
            observed.append(isinstance(dialog, QMessageBox))
            if isinstance(dialog, QMessageBox):
                observed.append(dialog.defaultButton() is dialog.button(QMessageBox.StandardButton.No))
                observed.append(dialog.escapeButton() is dialog.button(QMessageBox.StandardButton.No))
                observed.append(dialog.button(QMessageBox.StandardButton.Yes).text() == "确认删除")
                observed.append(dialog.button(QMessageBox.StandardButton.No).text() == "取消")
                observed.append(dialog.grab().save(str(self.artifacts / "delete-dialog.png")))
                dialog.reject()

        QTimer.singleShot(50, cancel_dialog)
        self.assertFalse(pin.request_discard())
        self.assertEqual(observed, [True] * 6)
        self.assertIn(pin, self.controller.pins)

    def test_thumbnail_context_menu_can_be_opened(self):
        self.controller.add_pin(self.image())
        shelf = next(iter(self.controller.shelves.values()))
        _, transform, rect, _, _ = next(shelf.cards())
        point = transform.map(rect.center()).toPoint()
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, shelf.mapToGlobal(point))
        with patch("capturew.shelf.QMenu") as menu_class:
            QApplication.sendEvent(shelf, event)
            menu_class.return_value.exec.assert_called_once()

    def test_render_hanging_thumbnails(self):
        for color in ["#42aa96", "#6c8ed8", "#db9b65"]:
            sample = self.image()
            painter = QPainter(sample)
            painter.fillRect(0, 0, 400, 240, QColor("#f7f7f3"))
            painter.fillRect(18, 18, 364, 30, QColor(color))
            for row in range(4):
                painter.fillRect(24, 65 + row * 36, 95, 22, QColor(color))
                painter.fillRect(135, 65 + row * 36, 235, 10, QColor("#d9e1e8"))
            painter.end()
            self.controller.add_pin(sample)
        shelf = next(iter(self.controller.shelves.values()))
        shelf.animation.stop()
        shelf.swing = 0
        shelf.hovered = shelf.pins[0]
        shelf.rebuild_mask()
        canvas = QPixmap(shelf.width(), 230)
        painter = QPainter(canvas)
        gradient = QLinearGradient(0, 0, 0, 230)
        gradient.setColorAt(0, QColor("#86c9e4"))
        gradient.setColorAt(1, QColor("#e4e2d4"))
        painter.fillRect(canvas.rect(), gradient)
        painter.drawPixmap(0, 0, shelf.grab())
        painter.end()
        self.assertTrue(canvas.save(str(self.artifacts / "hanging-preview.png")))

    def test_capture_restores_only_previously_visible_windows(self):
        first = self.controller.add_pin(self.image())
        self.controller.toggle_pins()
        self.controller.window.show()
        self.controller.start_capture()
        self.assertFalse(self.controller.window.isVisible())
        self.assertFalse(first.isVisible())
        self.controller.finish_capture()
        self.assertTrue(self.controller.window.isVisible())
        self.assertFalse(first.isVisible())
        self.assertTrue(self.controller.hidden)

    def test_selected_capture_restores_and_creates_pin(self):
        self.controller.capturing = True
        self.controller.capture_selected(self.image(), QPoint(10, 10), QSize(200, 120))
        self.assertFalse(self.controller.capturing)
        self.assertEqual(len(self.controller.pins), 1)
        pin = self.controller.pins[0]
        self.assertEqual(pin.base_size, QSize(200, 120))
        self.assertEqual(pin.source.size(), QSize(400, 240))
        shelf = next(iter(self.controller.shelves.values()))
        self.assertIn(pin, shelf.pins)
        self.assertTrue(shelf.isVisible())
        self.assertTrue(pin.editor.isVisible())
        self.assertIsNone(self.app.activeModalWidget())
        pin.editor.close()
        self.assertIn(pin, shelf.pins)
        self.assertIn(pin, self.controller.pins)

    def test_auto_opened_editor_updates_hanging_screenshot_immediately(self):
        self.controller.capture_selected(self.image(), QPoint(10, 10), QSize(200, 120))
        pin = self.controller.pins[0]
        pin.document.add("rectangle", QRect(30, 30, 120, 70).toRectF(), "#00ff00", width=8)
        self.assertEqual(pin.rendered_image().toImage().pixelColor(70, 30), QColor("#00ff00"))
        self.assertTrue(pin.editor.isVisible())
        self.assertTrue(next(iter(self.controller.shelves.values())).isVisible())

    def test_empty_clipboard_is_explained(self):
        self.app.clipboard().clear()
        self.controller.pin_clipboard()
        self.assertEqual(self.controller.pins, [])
        self.assertIn("剪贴板里没有图片", self.controller.window.status.text())

    def test_launcher_renders_to_preview(self):
        self.controller.window.show()
        self.app.processEvents()
        self.assertTrue(self.controller.window.grab().save(str(self.artifacts / "launcher.png")))
        self.assertEqual(self.controller.window.capture_button.text(), "＋  框选截图    Ctrl + Alt + A")


if __name__ == "__main__":
    unittest.main()
