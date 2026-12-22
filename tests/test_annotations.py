import os
from pathlib import Path
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QMimeData, QPoint, QPointF, QRectF, QSize, QSizeF, Qt
from PySide6.QtGui import QColor, QImage, QInputMethodEvent, QMouseEvent, QPainter, QPixmap, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractSpinBox, QApplication, QPushButton

from capturew.app import Controller, STYLE
from capturew.pin import PinWindow


class AnnotationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.app.setStyleSheet(STYLE)
        cls.artifacts = Path(__file__).resolve().parents[1] / "artifacts"
        cls.artifacts.mkdir(exist_ok=True)
        cls.clipboard_backup = None
        if cls.app.platformName() == "windows":
            mime = cls.app.clipboard().mimeData()
            cls.clipboard_backup = QMimeData()
            for fmt in mime.formats():
                cls.clipboard_backup.setData(fmt, mime.data(fmt))
            if mime.hasImage():
                cls.clipboard_backup.setImageData(mime.imageData())

    @classmethod
    def tearDownClass(cls):
        if cls.clipboard_backup is not None:
            cls.app.clipboard().setMimeData(cls.clipboard_backup)

    def setUp(self):
        original = QPixmap(640, 420)
        original.fill(QColor("#ffffff"))
        self.pin = PinWindow(original)
        self.document = self.pin.annotation_document()

    def tearDown(self):
        self.pin.discard()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def test_thumbnail_updates_without_full_resolution_composition(self):
        bounds = QSize(160, 160)
        item = self.document.add("rectangle", QRectF(40, 40, 160, 80), "#ff0000", width=16)
        item.setSelected(True)
        thumb = self.pin.thumbnail(bounds)
        self.assertEqual(thumb.toImage().pixelColor(20, 10), QColor("#ff0000"))
        self.assertEqual(self.pin.thumbnail(bounds).cacheKey(), thumb.cacheKey())
        item.setPos(40, 120)
        moved = self.pin.thumbnail(bounds)
        self.assertEqual(moved.toImage().pixelColor(20, 10), QColor("#ffffff"))
        self.assertEqual(moved.toImage().pixelColor(20, 30), QColor("#ff0000"))
        self.pin.rotate_right()
        self.assertEqual(self.pin.thumbnail(bounds).size(), moved.size().transposed())
        self.assertIsNone(self.document._composite)
        rotated = self.pin.rendered_image()
        self.assertEqual(self.pin.rendered_image().cacheKey(), rotated.cacheKey())
        item.set_style(color="#00ff00")
        self.assertNotEqual(self.pin.rendered_image().cacheKey(), rotated.cacheKey())

    def editor(self):
        self.pin.open_editor()
        self.app.processEvents()
        return self.pin.editor

    def draw(self, editor, kind, start, end, modifiers=Qt.KeyboardModifier.NoModifier):
        editor.view.set_tool(kind)
        viewport = editor.view.viewport()
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, modifiers, editor.view.mapFromScene(start))
        QTest.mouseMove(viewport, editor.view.mapFromScene(end))
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, modifiers, editor.view.mapFromScene(end))
        return self.document.annotations[-1]

    def move_on_canvas(self, editor, point):
        viewport = editor.view.viewport()
        local = editor.view.mapFromScene(point)
        QApplication.sendEvent(viewport, QMouseEvent(QEvent.Type.MouseMove, QPointF(local),
                              QPointF(viewport.mapToGlobal(local)), Qt.MouseButton.NoButton,
                              Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))

    def test_rendered_output_preserves_original_pixels_without_annotations(self):
        self.assertEqual(self.pin.rendered_image().toImage(), self.pin.source.toImage())

    def test_toolbar_icons_keep_tool_selection_and_chinese_labels(self):
        editor = self.editor()
        for kind, button in editor.buttons.items():
            with self.subTest(kind=kind):
                self.assertFalse(button.icon().isNull())
                self.assertEqual(button.text(), "")
                self.assertTrue(button.toolTip())
                self.assertEqual(button.accessibleName(), button.toolTip())
                QTest.mouseClick(button, Qt.MouseButton.LeftButton)
                self.assertEqual(editor.view.tool, kind)
                self.assertTrue(button.isChecked())

    def test_drawing_tools_remain_active_for_consecutive_annotations(self):
        editor = self.editor()
        for kind in ["rectangle", "ellipse", "arrow", "brush", "highlight", "mosaic"]:
            QTest.mouseClick(editor.buttons[kind], Qt.MouseButton.LeftButton)
            for offset in [0, 80]:
                with self.subTest(kind=kind, offset=offset):
                    start = editor.view.mapFromScene(QPointF(80, 80 + offset))
                    end = editor.view.mapFromScene(QPointF(230, 140 + offset))
                    QTest.mousePress(editor.view.viewport(), Qt.MouseButton.LeftButton, pos=start)
                    QTest.mouseRelease(editor.view.viewport(), Qt.MouseButton.LeftButton, pos=end)
                    self.assertEqual(self.document.annotations[-1].kind, kind)
                    self.assertEqual(editor.view.tool, kind)
                    self.assertTrue(editor.buttons[kind].isChecked())
        self.assertEqual(len(self.document.annotations), 12)
        QTest.mouseClick(editor.buttons["select"], Qt.MouseButton.LeftButton)
        self.assertEqual(editor.view.tool, "select")

    def test_line_dash_toggle_remains_editable_and_is_in_copy_and_png(self):
        editor = self.editor()
        editor.view.set_tool("line")
        editor.width_spin.setValue(4)
        QTest.mouseClick(editor.dash_button, Qt.MouseButton.LeftButton)
        item = self.draw(editor, "line", QPointF(80, 100), QPointF(380, 100))
        self.assertTrue(item.dashed)
        self.assertEqual(editor.view.tool, "line")
        image = self.document.rendered().toImage().copy()
        colors = [image.pixelColor(x, 100) for x in range(90, 370)]
        self.assertIn(item.color, colors)
        self.assertIn(QColor("white"), colors)
        self.pin.copy_image()
        self.assertEqual(self.app.clipboard().image().convertToFormat(QImage.Format.Format_ARGB32),
                         image.convertToFormat(QImage.Format.Format_ARGB32))
        target = self.artifacts / "dashed-line-output.png"
        self.assertTrue(self.pin.save_to(target))
        self.assertEqual(QImage(str(target)).convertToFormat(QImage.Format.Format_ARGB32),
                         image.convertToFormat(QImage.Format.Format_ARGB32))
        editor.view.set_tool("select")
        self.assertTrue(editor.dash_button.isChecked())
        QTest.mouseClick(editor.dash_button, Qt.MouseButton.LeftButton)
        self.assertFalse(item.dashed)
        solid = self.document.rendered().toImage()
        self.assertTrue(all(solid.pixelColor(x, 100) == item.color for x in range(90, 370)))
        item.setPos(200, 180)
        item.resize_to(QSizeF(220, 80))
        item.set_style(dashed=True, color="#2277cc", width=6)
        self.assertTrue(item.dashed)
        self.assertTrue(item.shape().contains(item.path().pointAtPercent(.5)))
        self.assertNotEqual(self.document.rendered().toImage(), image)

    def test_dash_style_applies_to_shapes_brush_and_highlight(self):
        editor = self.editor()
        for kind in ["line", "ellipse", "rectangle", "brush", "highlight"]:
            with self.subTest(kind=kind):
                editor.view.set_tool(kind)
                self.assertTrue(editor.dash_button.isEnabled())
                editor.dash_button.setChecked(True)
                item = self.draw(editor, kind, QPointF(80, 80), QPointF(380, 220))
                self.assertTrue(item.dashed)
                image = self.document.rendered().toImage().copy()
                points = [item.mapToScene(item.path().pointAtPercent(index / 400)).toPoint()
                          for index in range(1, 400)]
                self.assertTrue(any(image.pixelColor(point) == QColor("white") for point in points))
                self.assertTrue(any(image.pixelColor(point) != QColor("white") for point in points))
                target = self.artifacts / f"dashed-{kind}.png"
                self.assertTrue(self.pin.save_to(target))
                self.assertEqual(QImage(str(target)).convertToFormat(QImage.Format.Format_ARGB32),
                                 image.convertToFormat(QImage.Format.Format_ARGB32))
                editor.view.set_tool("select")
                editor.dash_button.setChecked(False)
                self.assertFalse(item.dashed)
                solid = self.document.rendered().toImage()
                self.assertTrue(all(solid.pixelColor(point) != QColor("white") for point in points))
                self.document.remove(item)
        for kind in ["text", "arrow", "mosaic", "picker"]:
            editor.view.set_tool(kind)
            self.assertFalse(editor.dash_button.isEnabled())

    def test_toolbar_order_compact_fields_and_removed_actions(self):
        editor = self.editor()
        self.assertEqual(list(editor.buttons)[:6], ["select", "line", "ellipse", "rectangle", "text", "arrow"])
        self.assertFalse(hasattr(editor, "edit_text_button"))
        texts = [button.text() for button in editor.findChildren(QPushButton)]
        self.assertNotIn("编辑文字", texts)
        self.assertNotIn("删除选中", texts)
        for spin, value in [(editor.width_spin, 100), (editor.font_spin, 200)]:
            spin.setValue(value)
            self.assertEqual(spin.buttonSymbols(), QAbstractSpinBox.ButtonSymbols.UpDownArrows)
            self.assertLessEqual(spin.width(), 90)
            self.assertGreaterEqual(spin.lineEdit().width(), spin.fontMetrics().horizontalAdvance(str(value)))
            self.assertEqual(spin.text(), str(value))

    def test_right_click_returns_to_selection_and_cancels_unfinished_drawing(self):
        editor = self.editor()
        existing = self.document.add("rectangle", QRectF(50, 50, 100, 80))
        for tool in editor.buttons:
            editor.view.set_tool(tool)
            QTest.mouseClick(editor.view.viewport(), Qt.MouseButton.RightButton,
                             pos=editor.view.mapFromScene(QPointF(400, 300)))
            self.assertEqual(editor.view.tool, "select")
            self.assertTrue(editor.buttons["select"].isChecked())
            self.assertEqual(self.document.annotations, [existing])
        editor.view.set_tool("line")
        QTest.mousePress(editor.view.viewport(), Qt.MouseButton.LeftButton,
                         pos=editor.view.mapFromScene(QPointF(200, 200)))
        self.assertEqual(len(self.document.annotations), 2)
        QTest.mouseClick(editor.view.viewport(), Qt.MouseButton.RightButton,
                         pos=editor.view.mapFromScene(QPointF(250, 230)))
        QTest.mouseRelease(editor.view.viewport(), Qt.MouseButton.LeftButton,
                           pos=editor.view.mapFromScene(QPointF(250, 230)))
        self.assertIsNone(editor.view._drawing)
        self.assertEqual(self.document.annotations, [existing])
        editor.view.set_tool("text")
        editor.add_text(QPointF(300, 100))
        QTest.keyClicks(editor.view.viewport(), "keep text")
        QTest.mouseClick(editor.view.viewport(), Qt.MouseButton.RightButton,
                         pos=editor.view.mapFromScene(QPointF(400, 300)))
        self.assertEqual(editor.view.tool, "select")
        self.assertEqual(self.document.annotations[-1].text, "keep text")
        self.assertFalse(self.document.annotations[-1].editing)

    def test_text_tool_remains_active_for_consecutive_inline_labels(self):
        editor = self.editor()
        QTest.mouseClick(editor.buttons["text"], Qt.MouseButton.LeftButton)
        for point, text in [(QPointF(70, 70), "first"), (QPointF(300, 200), "second")]:
            QTest.mouseClick(editor.view.viewport(), Qt.MouseButton.LeftButton,
                             pos=editor.view.mapFromScene(point))
            QTest.keyClicks(editor.view.viewport(), text)
            self.assertEqual(editor.view.tool, "text")
        self.assertEqual([item.text for item in self.document.annotations], ["first", "second"])
        QTest.mouseClick(editor.buttons["rectangle"], Qt.MouseButton.LeftButton)
        self.assertEqual(editor.view.tool, "rectangle")
        self.assertFalse(any(item.editing for item in self.document.annotations))

    def test_picker_samples_composite_at_zoom_and_copies_hex_without_editing(self):
        editor = self.editor()
        item = self.document.add("rectangle", QRectF(100, 100, 200, 100), "#12ab67", width=20)
        item.setSelected(True)
        before = self.document.rendered().toImage().copy()
        original_color = QColor(editor.view.color)
        editor.view.resetTransform()
        editor.view.scale(.75, .75)
        self.assertFalse(hasattr(editor, "copy_color_button"))
        QTest.mouseClick(editor.buttons["picker"], Qt.MouseButton.LeftButton)
        QTest.mouseClick(editor.view.viewport(), Qt.MouseButton.LeftButton,
                         pos=editor.view.mapFromScene(QPointF(150, 100)))
        self.assertEqual(editor.picked_color.text(), "#12AB67")
        self.assertEqual(editor.view.tool, "picker")
        self.assertEqual(editor.view.color, original_color)
        self.assertEqual(self.document.annotations, [item])
        self.assertEqual(self.document.rendered().toImage(), before)
        self.assertEqual(self.app.clipboard().text(), "#12AB67")
        self.assertTrue(editor.picked_color.isReadOnly())

    def test_picker_escape_cancels_without_closing_editor_or_adding_annotation(self):
        editor = self.editor()
        editor.view.set_tool("picker")
        editor.view.setFocus()
        QTest.keyClick(editor.view.viewport(), Qt.Key.Key_Escape)
        self.assertEqual(editor.view.tool, "select")
        self.assertTrue(editor.isVisible())
        self.assertEqual(self.document.annotations, [])
        self.assertEqual(editor.picked_color.text(), "")

    def test_picker_live_preview_background_and_click_applies_to_selected(self):
        editor = self.editor()
        item = self.document.add("rectangle", QRectF(100, 100, 200, 100), "#12ab67", width=20)
        item.setSelected(True)
        editor.view.set_tool("picker")
        self.assertTrue(item.isSelected())
        self.move_on_canvas(editor, QPointF(150, 100))
        self.assertEqual(editor.picked_color.text(), "#12AB67")
        self.assertIn("background: #12ab67", editor.picked_color.styleSheet())
        point = editor.view.mapFromScene(QPointF(400, 300))
        self.move_on_canvas(editor, QPointF(400, 300))
        self.assertEqual(editor.picked_color.text(), "#FFFFFF")
        self.assertIn("background: #ffffff", editor.picked_color.styleSheet())
        self.assertEqual(item.color, QColor("#12ab67"))
        self.assertEqual(editor.view.color, QColor("#12ab67"))
        QTest.mouseClick(editor.view.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.assertEqual(item.color, QColor("white"))
        self.assertEqual(editor.view.color, QColor("white"))
        self.assertIn("background: #ffffff", editor.color_button.styleSheet())
        self.assertEqual(editor.view.tool, "picker")

    def test_picker_cancel_after_preview_keeps_annotation_color(self):
        editor = self.editor()
        previous = QColor(editor.view.color)
        self.app.clipboard().setText("keep clipboard")
        editor.view.set_tool("picker")
        self.move_on_canvas(editor, QPointF(400, 300))
        self.assertEqual(editor.picked_color.text(), "#FFFFFF")
        self.assertEqual(self.app.clipboard().text(), "keep clipboard")
        editor.view.setFocus()
        QTest.keyClick(editor.view.viewport(), Qt.Key.Key_Escape)
        self.assertEqual(editor.view.color, previous)
        self.assertEqual(self.app.clipboard().text(), "keep clipboard")
        self.assertTrue(editor.isVisible())

    def test_arrow_filled_head_hit_area_and_short_reverse_geometry(self):
        item = self.document.add("arrow", QRectF(100, 100, 200, 1), "#ff0000", width=6,
                                 points=[QPointF(0, 0), QPointF(1, 0)])
        # Head wing must be filled and selectable, with a fine tail and sharp tip.
        self.assertTrue(item.path().contains(QPointF(178, 8)))
        self.assertTrue(item.shape().contains(QPointF(178, 8)))
        image = self.document.rendered().toImage()
        self.assertEqual(image.pixelColor(278, 108), QColor("red"))
        self.assertEqual(image.pixelColor(105, 103), QColor("white"))
        for start, end in [(QPointF(1, 1), QPointF(0, 0)),
                           (QPointF(0, 0), QPointF(0, 1)),
                           (QPointF(0, 0), QPointF(1, 0))]:
            item.points = [start, end]
            item.resize_to(QSizeF(8, 8))
            self.assertTrue(item.boundingRect().contains(item.path().boundingRect()))

    def test_all_graphics_tools_render_and_remain_editable(self):
        examples = [("rectangle", QPoint(100, 50)), ("ellipse", QPoint(150, 50)),
                    ("arrow", QPoint(150, 100)), ("brush", QPoint(150, 100)),
                    ("highlight", QPoint(150, 100))]
        for kind, point in examples:
            with self.subTest(kind=kind):
                item = self.document.add(kind, QRectF(100, 50, 100, 100), "#ff0000", width=12)
                pixel = self.document.rendered().toImage().pixelColor(point)
                self.assertEqual(pixel.red(), 255)
                if kind == "highlight":
                    self.assertGreater(pixel.green(), 100)
                    self.assertLess(pixel.green(), 240)
                else:
                    self.assertLess(pixel.green(), 30)
                item.set_style(color="#0000ff", width=8)
                item.setPos(200, 50)
                item.resize_to(QSizeF(130, 110))
                self.assertEqual(item.color, QColor("#0000ff"))
                self.assertEqual(item.size, QSizeF(130, 110))
                self.document.remove(item)
        self.assertEqual(self.pin.source.toImage().pixelColor(150, 100), QColor("white"))

    def test_selected_controls_are_excluded_from_export_without_losing_selection(self):
        item = self.document.add("rectangle", QRectF(80, 80, 200, 120), "#ff0000")
        expected = self.document.rendered().toImage().copy()
        item.setSelected(True)
        self.document.invalidate()
        self.assertEqual(self.document.rendered().toImage(), expected)
        self.assertTrue(item.isSelected())

    def test_copy_and_png_include_annotations_at_original_resolution(self):
        item = self.document.add("rectangle", QRectF(80, 80, 200, 120), "#00a060", width=12)
        item.setSelected(True)
        self.pin.set_scale(.5)
        self.pin.setWindowOpacity(.3)
        self.pin.copy_image()
        copied = self.app.clipboard().image()
        self.assertEqual(copied.size(), self.pin.source.size())
        self.assertEqual(copied.pixelColor(150, 80), QColor("#00a060"))
        self.assertEqual(copied.pixelColor(150, 120), QColor("white"))
        target = self.artifacts / "annotated-output.png"
        self.assertTrue(self.pin.save_to(target))
        self.assertEqual(QImage(str(target)).convertToFormat(QImage.Format.Format_ARGB32),
                         copied.convertToFormat(QImage.Format.Format_ARGB32))
        self.assertEqual(self.pin.source.toImage().pixelColor(150, 80), QColor("white"))

    def test_style_change_move_and_resize_invalidate_composite(self):
        item = self.document.add("rectangle", QRectF(30, 30, 100, 60), "#ff0000", width=10)
        before = self.document.rendered().toImage().copy()
        item.set_style(color="#0000ff")
        item.setPos(200, 100)
        item.resize_to(QSizeF(150, 90))
        after = self.document.rendered().toImage()
        self.assertNotEqual(after, before)
        self.assertEqual(after.pixelColor(50, 30), QColor("white"))
        self.assertEqual(after.pixelColor(250, 100), QColor("blue"))

    def test_zoomed_canvas_draws_in_original_image_coordinates(self):
        editor = self.editor()
        editor.view.resetTransform()
        editor.view.scale(.75, .75)
        item = self.draw(editor, "rectangle", QPointF(100, 100), QPointF(300, 220))
        self.assertAlmostEqual(item.pos().x(), 100, delta=2)
        self.assertAlmostEqual(item.pos().y(), 100, delta=2)
        self.assertAlmostEqual(item.size.width(), 200, delta=2)
        self.assertAlmostEqual(item.size.height(), 120, delta=2)
        self.assertEqual(editor.view.tool, "rectangle")

    def test_reverse_stroke_uses_one_notification_and_keeps_shape_on_resize(self):
        view = self.editor().view
        view.set_tool("brush")
        start = view.mapFromScene(QPointF(320, 280))
        QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
        item = view._drawing
        events = []
        self.document.changed.connect(lambda: events.append(1))
        view.update_drawing(QPointF(220, 180))
        view.update_drawing(QPointF(120, 220))
        self.assertEqual(len(events), 2)
        self.assertEqual(item.path().elementCount(), 3)
        self.assertIs(item.path(), item.path())
        end = view.mapFromScene(QPointF(60, 100))
        QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)
        path = item.path()
        self.assertEqual(len(item.points), path.elementCount())
        item.resize_to(item.size * 2)
        self.assertAlmostEqual(item.path().elementAt(1).x, 2 * path.elementAt(1).x)
        self.assertAlmostEqual(item.path().elementAt(1).y, 2 * path.elementAt(1).y)

    def test_reverse_arrow_and_freehand_tools(self):
        editor = self.editor()
        arrow = self.draw(editor, "arrow", QPointF(300, 220), QPointF(100, 100))
        self.assertGreater(arrow.points[0].x(), arrow.points[-1].x())
        self.assertGreater(arrow.points[0].y(), arrow.points[-1].y())
        for tool in ["brush", "highlight"]:
            item = self.draw(editor, tool, QPointF(80, 120), QPointF(250, 180))
            self.assertEqual(item.kind, tool)
            self.assertGreaterEqual(len(item.points), 2)
        self.assertGreaterEqual(item.line_width, 18)

    def test_mosaic_brush_pixels_editing_copy_and_save(self):
        self.pin.discard()
        original = QPixmap(640, 420)
        painter = QPainter(original)
        for x in range(640):
            painter.fillRect(x, 0, 1, 420, QColor("red" if x % 2 else "blue"))
        painter.end()
        self.pin = PinWindow(original)
        self.document = self.pin.annotation_document()
        editor = self.editor()
        editor.width_spin.setValue(30)
        item = self.draw(editor, "mosaic", QPointF(80, 100), QPointF(240, 100))
        image = self.document.rendered().toImage().copy()
        pixel = image.pixelColor(150, 100)
        self.assertGreater(pixel.red(), 60)
        self.assertGreater(pixel.blue(), 60)
        self.assertEqual(pixel, image.pixelColor(151, 100))
        self.assertEqual(image.pixelColor(150, 130), original.toImage().pixelColor(150, 130))
        self.assertEqual(self.pin.source.toImage(), original.toImage())
        self.pin.copy_image()
        self.assertEqual(self.app.clipboard().image().pixelColor(150, 100), pixel)
        target = self.artifacts / "mosaic-output.png"
        self.assertTrue(self.pin.save_to(target))
        self.assertEqual(QImage(str(target)).pixelColor(150, 100), pixel)
        item.setPos(300, 200)
        item.resize_to(QSizeF(200, 40))
        item.set_style(width=50)
        moved = self.document.rendered().toImage()
        self.assertEqual(moved.pixelColor(150, 100), original.toImage().pixelColor(150, 100))
        self.assertNotEqual(moved.pixelColor(350, 210), original.toImage().pixelColor(350, 210))
        editor.remove_selected()
        self.assertEqual(self.document.rendered().toImage(), original.toImage())

    def test_mosaic_single_click_retains_round_editable_mark(self):
        editor = self.editor()
        editor.view.set_tool("mosaic")
        QTest.mouseClick(editor.view.viewport(), Qt.MouseButton.LeftButton,
                         pos=editor.view.mapFromScene(QPointF(100, 100)))
        self.assertEqual(len(self.document.annotations), 1)
        item = self.document.annotations[0]
        self.assertEqual(item.kind, "mosaic")
        self.assertTrue(item.shape().contains(QPointF()))
        self.assertFalse(item.shape().contains(QPointF(-20, -20)))

    def test_shift_draws_a_circle(self):
        editor = self.editor()
        item = self.draw(editor, "ellipse", QPointF(100, 100), QPointF(280, 220), Qt.KeyboardModifier.ShiftModifier)
        self.assertAlmostEqual(item.size.width(), item.size.height(), delta=2)

    def test_text_add_reedit_color_and_font_size(self):
        editor = self.editor()
        editor.view.set_tool("text")
        QTest.mouseClick(editor.view.viewport(), Qt.MouseButton.LeftButton,
                         pos=editor.view.mapFromScene(QPointF(60, 60)))
        self.assertIsNone(self.app.activeModalWidget())
        QTest.keyClicks(editor.view.viewport(), "First note")
        item = self.document.annotations[0]
        self.assertEqual(item.kind, "text")
        self.assertEqual(item.text, "First note")
        initial_size = QSizeF(item.size)
        editor.font_spin.setValue(48)
        editor.apply_color(QColor("#247acc"))
        self.assertEqual(item.font_size, 48)
        self.assertGreater(item.size.height(), initial_size.height())
        self.assertEqual(item.color, QColor("#247acc"))
        QTest.keyClick(editor.view.viewport(), Qt.Key.Key_Escape)
        QTest.mouseDClick(editor.view.viewport(), Qt.MouseButton.LeftButton,
                          pos=editor.view.mapFromScene(item.mapToScene(item.rect().center())))
        QTest.keyClick(editor.view.viewport(), Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClicks(editor.view.viewport(), "Edited note")
        self.assertEqual(item.text, "Edited note")
        self.assertNotEqual(self.document.rendered().toImage(), self.pin.source.toImage())

    def test_editor_close_and_reopen_retains_editable_objects(self):
        editor = self.editor()
        item = self.document.add("text", QRectF(50, 50, 1, 1), "#dd3344", text="Keep editing")
        editor.close()
        self.pin.open_editor()
        self.assertIs(self.pin.editor, editor)
        self.assertIn(item, self.document.annotations)
        item.set_text("Still editable")
        self.assertEqual(item.text, "Still editable")

    def test_preview_close_hides_editor_and_preserves_annotations(self):
        self.pin.shelf_managed = True
        editor = self.editor()
        item = self.document.add("rectangle", QRectF(50, 50, 100, 80), "#00aa88")
        self.pin.close()
        self.assertFalse(editor.isVisible())
        self.pin.open_editor()
        self.assertTrue(editor.isVisible())
        self.assertIn(item, self.document.annotations)

    def test_editor_is_normal_window_and_restores_preview_when_finished(self):
        self.pin.show()
        editor = self.editor()
        self.assertFalse(editor.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        self.assertIsNone(editor.parentWidget())
        self.assertIsNone(editor.windowHandle().transientParent())
        if self.app.platformName() == "windows":
            import ctypes
            from ctypes import wintypes
            get_style = ctypes.WinDLL("user32").GetWindowLongW
            get_style.argtypes = [wintypes.HWND, ctypes.c_int]
            get_style.restype = wintypes.LONG
            self.assertFalse(get_style(int(editor.winId()), -20) & 0x8)
        self.assertFalse(self.pin.isVisible())
        editor.close()
        self.assertTrue(self.pin.isVisible())

    def test_capture_hides_and_restores_open_editor(self):
        controller = Controller(self.app, enable_system=False)
        pin = controller.add_pin(self.pin.source)
        pin.open_editor()
        try:
            self.assertTrue(pin.editor.isVisible())
            controller.start_capture()
            self.assertFalse(pin.editor.isVisible())
            controller.finish_capture()
            self.assertTrue(pin.editor.isVisible())
        finally:
            for existing in list(controller.pins):
                existing.discard()
            for shelf in controller.shelves.values():
                shelf.close()
                shelf.deleteLater()
            controller.window.deleteLater()

    def test_inline_text_accepts_chinese_input_method_and_multiline(self):
        editor = self.editor()
        editor.view.set_tool("text")
        QTest.mouseClick(editor.view.viewport(), Qt.MouseButton.LeftButton,
                         pos=editor.view.mapFromScene(QPointF(70, 80)))
        item = self.document.annotations[0]
        self.assertTrue(item.editing)
        self.assertIs(editor.document.scene.focusItem(), item.inline)
        for text in ["可编辑文字", "第二行"]:
            event = QInputMethodEvent()
            event.setCommitString(text)
            QApplication.sendEvent(self.app.focusWidget(), event)
            if text == "可编辑文字":
                QTest.keyClick(editor.view.viewport(), Qt.Key.Key_Return)
        self.assertEqual(item.text, "可编辑文字\n第二行")
        self.assertIsNone(self.app.activeModalWidget())
        self.app.processEvents()
        self.assertTrue(editor.grab().save(str(self.artifacts / "inline-text.png")))
        QTest.mouseClick(editor.view.viewport(), Qt.MouseButton.LeftButton,
                         pos=editor.view.mapFromScene(QPointF(500, 350)))
        self.assertFalse(item.editing)
        self.assertIn(item, self.document.annotations)

    def test_empty_inline_text_is_removed_when_finishing(self):
        editor = self.editor()
        editor.view.set_tool("text")
        QTest.mouseClick(editor.view.viewport(), Qt.MouseButton.LeftButton,
                         pos=editor.view.mapFromScene(QPointF(60, 60)))
        self.assertEqual(len(self.document.annotations), 1)
        QTest.keyClick(editor.view.viewport(), Qt.Key.Key_Escape)
        self.assertEqual(self.document.annotations, [])
        self.assertTrue(editor.isVisible())

    def test_inline_cursor_and_selection_are_excluded_from_copy(self):
        editor = self.editor()
        item = self.document.add("text", QRectF(60, 60, 1, 1), "#cc2244", text="Copy this text")
        expected = self.document.rendered().toImage().copy()
        editor.edit_text(item)
        cursor = item.inline.textCursor()
        cursor.select(QTextCursor.SelectionType.Document)
        item.inline.setTextCursor(cursor)
        self.document.invalidate()
        self.pin.copy_image()
        self.assertEqual(self.app.clipboard().image().convertToFormat(QImage.Format.Format_ARGB32),
                         expected.convertToFormat(QImage.Format.Format_ARGB32))
        self.assertTrue(item.editing)
        self.assertTrue(item.inline.textCursor().hasSelection())

    def test_selection_moves_and_resizes_existing_shape(self):
        editor = self.editor()
        item = self.document.add("rectangle", QRectF(100, 100, 150, 80), "#2255ff")
        item.setSelected(True)
        viewport = editor.view.viewport()
        start = item.mapToScene(item.rect().center())
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=editor.view.mapFromScene(start))
        QTest.mouseMove(viewport, editor.view.mapFromScene(start + QPointF(35, 25)))
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=editor.view.mapFromScene(start + QPointF(35, 25)))
        self.assertAlmostEqual(item.pos().x(), 135, delta=2)
        self.assertAlmostEqual(item.pos().y(), 125, delta=2)
        handle = item.mapToScene(item.handle_rect().center())
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=editor.view.mapFromScene(handle))
        target = item.pos() + QPointF(220, 130)
        QTest.mouseMove(viewport, editor.view.mapFromScene(target))
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=editor.view.mapFromScene(target))
        self.assertAlmostEqual(item.size.width(), 220, delta=2)
        self.assertAlmostEqual(item.size.height(), 130, delta=2)

    def test_remove_selected_annotation_restores_image_pixels(self):
        editor = self.editor()
        item = self.document.add("rectangle", QRectF(50, 50, 100, 100), "#ff0000")
        item.setSelected(True)
        editor.remove_selected()
        self.assertEqual(self.document.annotations, [])
        self.assertEqual(self.pin.rendered_image().toImage(), self.pin.source.toImage())

    def test_delete_key_removes_shapes_but_edits_inline_text(self):
        editor = self.editor()
        shape = self.document.add("rectangle", QRectF(50, 50, 100, 100))
        shape.setSelected(True)
        editor.view.setFocus()
        QTest.keyClick(editor.view.viewport(), Qt.Key.Key_Delete)
        self.assertEqual(self.document.annotations, [])
        editor.add_text(QPointF(60, 60))
        item = self.document.annotations[0]
        QTest.keyClicks(editor.view.viewport(), "abc")
        QTest.keyClick(editor.view.viewport(), Qt.Key.Key_Home)
        QTest.keyClick(editor.view.viewport(), Qt.Key.Key_Delete)
        self.assertIn(item, self.document.annotations)
        self.assertEqual(item.text, "bc")

    def test_horizontal_arrow_has_usable_resize_handle_and_can_change_direction(self):
        editor = self.editor()
        item = self.document.add("arrow", QRectF(100, 100, 180, 1), "#ff0000",
                                 points=[QPointF(0, 0), QPointF(1, 0)])
        item.setSelected(True)
        self.assertGreaterEqual(item.handle_rect().height() * editor.view.transform().m11(), 8)
        self.assertTrue(item.shape().contains(item.handle_rect().center()))
        item.resize_to(QSizeF(200, 100))
        self.assertGreater(item.points[-1].y(), item.points[0].y())

    def test_render_editor_preview(self):
        editor = self.editor()
        self.document.add("text", QRectF(50, 38, 1, 1), "#2777bd", font_size=32, text="Editable annotations")
        self.document.add("rectangle", QRectF(50, 110, 200, 100), "#ed637b", width=5)
        self.document.add("ellipse", QRectF(310, 90, 140, 140), "#39a687", width=5)
        self.document.add("arrow", QRectF(260, 250, 170, 100), "#8865bd", width=6)
        self.document.add("line", QRectF(50, 260, 170, 1), "#2777bd", width=5, dashed=True,
                          points=[QPointF(0, 0), QPointF(1, 0)])
        self.document.add("highlight", QRectF(50, 310, 150, 1), "#efd028", width=24)
        self.app.processEvents()
        self.assertTrue(editor.grab().save(str(self.artifacts / "annotation-editor.png")))


if __name__ == "__main__":
    unittest.main()
