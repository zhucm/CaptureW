import os
from pathlib import Path
from threading import Event, get_ident
from time import monotonic, sleep
import unittest
from unittest.mock import patch
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QPointF, QRectF, QSize
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QApplication

from capturew.app import Controller
from capturew.session import encode_png, load_session


class SessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.path = Path(__file__).resolve().parents[1] / "artifacts" / f"session-{uuid4().hex}.json"
        self.controllers = []

    def controller(self):
        controller = Controller(self.app, enable_system=False, session_path=self.path)
        self.controllers.append(controller)
        return controller

    def image(self, color):
        image = QPixmap(240, 120)
        image.fill(QColor(color))
        return image

    def tearDown(self):
        for controller in self.controllers:
            controller._quitting = True
            controller.session_timer.stop()
            for pin in list(controller.pins):
                pin.discard()
            for shelf in controller.shelves.values():
                shelf.close()
                shelf.deleteLater()
            controller.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def test_round_trip_preserves_order_pixels_annotations_rotation_and_logical_size(self):
        controller = self.controller()
        first = controller.add_pin(self.image("#123456"), logical_size=QSize(120, 60))
        document = first.annotation_document()
        document.add("rectangle", QRectF(30, 20, 60, 40), "#ff0000", width=8)
        first.rotate_right()
        second = controller.add_pin(self.image("#abcdef"))
        expected = [pin.rendered_image().toImage() for pin in controller.pins]
        controller.persist_session()
        restored = self.controller()
        self.assertEqual(len(restored.pins), 2)
        self.assertEqual([pin.rendered_image().toImage() for pin in restored.pins], expected)
        self.assertEqual(restored.pins[0].base_size, QSize(60, 120))
        self.assertTrue(all(not pin.isVisible() and pin.editor is None for pin in restored.pins))
        self.assertFalse(restored.session_timer.isActive())
        self.assertEqual(second.source.toImage(), expected[1])

    def test_background_snapshot_matches_preview_and_survives_later_edits(self):
        controller = self.controller()
        pin = controller.add_pin(self.image("#ffffff"))
        doc = pin.annotation_document()
        for i, kind in enumerate(("brush", "highlight", "line", "ellipse", "rectangle", "arrow", "mosaic", "text")):
            item = doc.add(kind, QRectF(4 + i * 18, 12 + i * 6, 70, 50), "#bb2244", width=5,
                           text="截图", points=[QPointF(0, 0), QPointF(.4, .7), QPointF(1, .9)], dashed=True)
            item.setSelected(True)
        pin.rotate_left()
        with patch.object(pin, "rendered_image", side_effect=AssertionError("full-size UI render")):
            controller.auto_save()
        expected = pin.rendered_image().toImage()
        item.set_text("新内容")
        pin.rotate_right()
        controller.session_timer.stop()
        self.assertTrue(controller.finish_save())
        # Qt may drop the alpha channel when loading a fully opaque PNG.
        actual = load_session(self.path)[0][0].toImage()
        self.assertEqual(actual.convertToFormat(expected.format()), expected)
        self.assertTrue(controller.persist_session())
        expected = pin.rendered_image().toImage()
        actual = load_session(self.path)[0][0].toImage()
        self.assertEqual(actual.convertToFormat(expected.format()), expected)

    def test_restored_png_reused_and_evicted_when_pin_removed(self):
        controller = self.controller()
        controller.add_pin(self.image("#123456"))
        controller.persist_session()
        restored = self.controller()
        first = restored.pins[0]
        with patch("capturew.session.encode_png", wraps=encode_png) as encode:
            restored.add_pin(self.image("#abcdef"))
            restored.persist_session()
            self.assertEqual(encode.call_count, 1)
            first.discard()
            restored.persist_session()
            self.assertEqual(encode.call_count, 1)
            self.assertEqual(len(restored._png_cache), 1)
        self.assertEqual(load_session(self.path)[0][0].toImage().pixelColor(0, 0), QColor("#abcdef"))

    def wait_for_auto_save(self, controller):
        deadline = monotonic() + 2
        while controller.session_timer.isActive() and monotonic() < deadline:
            self.app.processEvents()
            sleep(.01)
        self.assertIsNone(controller._session_job)
        self.assertFalse(controller._session_dirty)

    def test_changes_auto_save_and_deleted_items_do_not_return(self):
        controller = self.controller()
        pin = controller.add_pin(self.image("#123456"))
        self.wait_for_auto_save(controller)
        self.assertEqual(len(load_session(self.path)), 1)
        pin.rotate_left()
        self.wait_for_auto_save(controller)
        self.assertEqual(load_session(self.path)[0][0].size(), QSize(120, 240))
        pin.discard()
        self.wait_for_auto_save(controller)
        self.assertEqual(load_session(self.path), [])
        self.assertEqual(self.controller().pins, [])

    def test_background_save_and_newer_edits_are_serialized_on_quit(self):
        controller = self.controller()
        pin = controller.add_pin(self.image("#123456"))
        controller.add_pin(self.image("#ffffff"))
        threads = []
        started, resume = Event(), Event()

        def encode(image):
            threads.append(get_ident())
            started.set()
            resume.wait(3)
            return encode_png(image)

        with patch("capturew.session.encode_png", side_effect=encode), patch.object(self.app, "quit"):
            try:
                controller.auto_save()
                self.assertTrue(started.wait(2))
                self.assertNotEqual(threads[0], get_ident())
                pin.rotate_right()
            finally:
                resume.set()
            controller.quit()
        self.assertEqual(len(threads), 3)
        self.assertEqual(load_session(self.path)[0][0].size(), QSize(120, 240))

    def test_quit_flushes_pending_changes_before_releasing_pins(self):
        controller = self.controller()
        controller.add_pin(self.image("#123456"))
        with patch.object(self.app, "quit"):
            controller.quit()
        self.assertEqual(len(load_session(self.path)), 1)
        self.assertEqual(controller.pins, [])
        self.assertFalse(controller.session_timer.isActive())

    def test_corrupt_session_is_reported_and_not_overwritten_without_changes(self):
        self.path.parent.mkdir(exist_ok=True)
        self.path.write_text("invalid json", encoding="utf-8")
        controller = self.controller()
        self.assertIn("加载失败", controller.window.status.text())
        self.assertEqual(controller.pins, [])
        controller.persist_session()
        self.assertEqual(self.path.read_text(encoding="utf-8"), "invalid json")

    def test_quit_keeps_images_when_saving_fails(self):
        controller = self.controller()
        pin = controller.add_pin(self.image("#123456"))
        with patch("capturew.app.save_session", side_effect=OSError("disk full")), patch.object(self.app, "quit") as quit_app:
            controller.quit()
        self.assertEqual(controller.pins, [pin])
        self.assertFalse(controller._quitting)
        self.assertIn("保存失败", controller.window.status.text())
        quit_app.assert_not_called()

    def test_failed_atomic_commit_retains_previous_session_and_reports_error(self):
        controller = self.controller()
        pin = controller.add_pin(self.image("#123456"))
        controller.persist_session()
        original = self.path.read_bytes()
        pin.rotate_right()
        with patch("capturew.session.QSaveFile.commit", return_value=False):
            controller.persist_session()
        self.assertIn("保存失败", controller.window.status.text())
        self.assertEqual(self.path.read_bytes(), original)
        self.assertTrue(controller._session_dirty)
