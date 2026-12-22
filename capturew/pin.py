"""Independent floating screenshot windows. The source image never scales."""

from datetime import datetime

from PySide6.QtCore import QEasingCurve, QPoint, QRectF, QSize, Qt, Signal, QVariantAnimation
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPainterPath, QPen, QPixmap, QRegion, QTransform
from PySide6.QtWidgets import QApplication, QFileDialog, QFrame, QHBoxLayout, QMenu, QMessageBox, QPushButton, QWidget


def preview_icon(kind):
    pixmap = QPixmap(48, 48)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(2, 2)
    painter.setPen(QPen(QColor("#f3f7fb"), 1.7, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    path = QPainterPath()
    if kind == "edit":
        path.moveTo(4, 20)
        path.lineTo(6, 14)
        path.lineTo(16, 4)
        path.lineTo(20, 8)
        path.lineTo(10, 18)
        path.closeSubpath()
        path.moveTo(14, 6)
        path.lineTo(18, 10)
    elif kind == "copy":
        path.addRoundedRect(QRectF(8, 8, 12, 13), 1, 1)
        path.moveTo(5, 16)
        path.lineTo(3, 16)
        path.lineTo(3, 3)
        path.lineTo(15, 3)
        path.lineTo(15, 5)
    elif kind == "save":
        path.addRoundedRect(QRectF(4, 3, 16, 18), 1, 1)
        path.addRect(QRectF(8, 3, 8, 6))
        path.addRect(QRectF(8, 14, 8, 7))
    elif kind in ("left", "right"):
        if kind == "right":
            painter.translate(24, 0)
            painter.scale(-1, 1)
        path.moveTo(5, 8)
        path.cubicTo(15, -2, 25, 11, 17, 19)
        path.cubicTo(13, 23, 6, 20, 5, 16)
        path.moveTo(5, 3)
        path.lineTo(5, 8)
        path.lineTo(10, 8)
    elif kind == "size":
        for x, y, dx, dy in [(4, 4, 1, 1), (20, 4, -1, 1), (4, 20, 1, -1), (20, 20, -1, -1)]:
            path.moveTo(x, y + dy * 5)
            path.lineTo(x, y)
            path.lineTo(x + dx * 5, y)
        path.addRect(QRectF(9, 9, 6, 6))
    elif kind == "close":
        path.moveTo(6, 6)
        path.lineTo(18, 18)
        path.moveTo(18, 6)
        path.lineTo(6, 18)
    painter.drawPath(path)
    painter.end()
    return QIcon(pixmap)


class PinWindow(QWidget):
    closed = Signal(object)
    changed = Signal()
    image_changed = Signal()
    MARGIN = 7

    def __init__(self, source: QPixmap, logical_size=None):
        super().__init__(None, Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.source = QPixmap(source)
        self.source.setDevicePixelRatio(1)
        self.document = None
        self.editor = None
        self._restore_preview_after_editing = False
        self.base_size = logical_size or self.source.size()
        self.scale = 1.0
        self.rotation = 0
        self.image_version = self.source.cacheKey()
        self._rotated = None
        self._thumbnail = None
        self.image_changed.connect(self.clear_image_cache)
        self.drag_offset = None
        self.shelf_managed = False
        self._discarding = False
        self._zoom_target = 1.0
        self._zoom_anchor = None
        self.zoom_animation = QVariantAnimation(self)
        self.zoom_animation.setDuration(150)
        self.zoom_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.zoom_animation.valueChanged.connect(self.apply_zoom_frame)
        self.setWindowTitle("CaptureW · 悬浮截图")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        self.setToolTip("拖动移动 · 滚轮缩放 · Ctrl+滚轮透明度 · 右键更多操作")
        self.toolbar = QFrame(self)
        self.toolbar.setObjectName("pinToolbar")
        self.toolbar.setStyleSheet("QFrame#pinToolbar { background: #142333; border-radius: 7px; }"
                                   "QPushButton { color: #f3f7fb; background: transparent; border: 0; padding: 0; }"
                                   "QPushButton:hover { background: #2d4357; border-radius: 4px; }")
        layout = QHBoxLayout(self.toolbar)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(0)
        for kind, label, callback in [("edit", "标注", self.open_editor), ("copy", "复制", self.copy_image),
                                      ("save", "保存", self.save_image), ("left", "左旋转 90°", self.rotate_left),
                                      ("right", "右旋转 90°", self.rotate_right),
                                      ("size", "原始大小", self.reset_size), ("close", "收起", self.close)]:
            button = QPushButton()
            button.setIcon(preview_icon(kind))
            button.setIconSize(QSize(22, 22))
            button.setFixedSize(32, 32)
            button.setToolTip(label)
            button.setAccessibleName(label)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(callback)
            layout.addWidget(button)
        self.toolbar.adjustSize()
        self.toolbar.hide()
        screen = QGuiApplication.primaryScreen()
        area = screen.availableGeometry().size() if screen else QSize(1600, 900)
        fit = min(1, area.width() * .75 / self.base_size.width(),
                  area.height() * .75 / self.base_size.height())
        self.set_scale(fit)

    def image_rect(self):
        return QRectF(self.MARGIN, self.MARGIN,
                      self.width() - self.MARGIN * 2, self.height() - self.MARGIN * 2)

    def set_scale(self, scale, anchor=None):
        self.zoom_animation.stop()
        self._zoom_target = self.clamp_scale(scale)
        self.apply_scale(self._zoom_target, anchor)

    def clamp_scale(self, scale):
        minimum = 32 / min(self.base_size.width(), self.base_size.height())
        maximum = max(minimum, min(8, 6000 / max(self.base_size.width(), self.base_size.height())))
        return max(minimum, min(maximum, scale))

    def apply_scale(self, scale, anchor=None, start_pos=None, start_size=None):
        self.scale = scale
        width = round(self.base_size.width() * scale) + 2 * self.MARGIN
        height = round(self.base_size.height() * scale) + 2 * self.MARGIN
        if anchor is None:
            self.resize(width, height)
        else:
            # Apply the anchored move and resize in one native geometry change.
            delta = anchor - (self.pos() if start_pos is None else start_pos)
            size = self.size() if start_size is None else start_size
            pos = anchor - QPoint(round(delta.x() * width / size.width()),
                                  round(delta.y() * height / size.height()))
            self.setGeometry(pos.x(), pos.y(), width, height)

    def smooth_zoom(self, steps, anchor):
        # Accumulate fast wheel input against the destination, not a partly drawn frame.
        self.zoom_animation.stop()
        self._zoom_target = self.clamp_scale(self._zoom_target * 1.12 ** steps)
        self._zoom_anchor = QPoint(anchor)
        self._zoom_start_pos = self.pos()
        self._zoom_start_size = self.size()
        self.zoom_animation.setStartValue(float(self.scale))
        self.zoom_animation.setEndValue(float(self._zoom_target))
        self.zoom_animation.start()

    def apply_zoom_frame(self, value):
        self.apply_scale(float(value), self._zoom_anchor, self._zoom_start_pos, self._zoom_start_size)

    def reset_size(self):
        self.set_scale(1)

    def rotate_left(self):
        self.rotate_image(-90)

    def rotate_right(self):
        self.rotate_image(90)

    def rotate_image(self, degrees):
        center = self.geometry().center()
        self.rotation = (self.rotation + degrees) % 360
        self.base_size = self.base_size.transposed()
        self.set_scale(self.scale)
        self.move(center - self.rect().center())
        self.image_changed.emit()
        self.update()
        self.show_toolbar()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setPen(Qt.PenStyle.NoPen)
        image = self.rendered_image()
        image_rect = self.image_rect()
        if not image.hasAlphaChannel():
            interior = image_rect.adjusted(6, 6, -6, -6).toRect()
            painter.setClipRegion(QRegion(self.rect()) - QRegion(interior))
        for inset, alpha in [(1, 12), (3, 20), (5, 35)]:
            painter.setBrush(QColor(0, 0, 0, alpha))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(inset, inset, -inset, -inset), 9, 9)
        clip = QPainterPath()
        clip.addRoundedRect(image_rect, 5, 5)
        painter.setClipPath(clip)
        painter.drawPixmap(image_rect, image, QRectF(image.rect()))
        painter.setClipping(False)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#78928e"), 1))
        painter.drawRoundedRect(image_rect, 5, 5)

    def resizeEvent(self, event):
        if hasattr(self, "toolbar"):
            self.toolbar.move(max(9, (self.width() - self.toolbar.width()) // 2), 11)
            if self.width() < self.toolbar.width() + 20:
                self.toolbar.hide()
            elif self.underMouse() and self.drag_offset is None:
                self.show_toolbar()
        super().resizeEvent(event)

    def show_toolbar(self):
        if self.width() >= self.toolbar.width() + 20 and self.height() > 65:
            self.toolbar.show()

    def enterEvent(self, event):
        if self.drag_offset is None:
            self.show_toolbar()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.toolbar.hide()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.zoom_animation.stop()
            self._zoom_target = self.scale
            self.drag_offset = event.globalPosition().toPoint() - self.pos()
            self.toolbar.hide()
            self.raise_()

    def mouseMoveEvent(self, event):
        if self.drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self.drag_offset)

    def mouseReleaseEvent(self, event):
        self.drag_offset = None
        if self.rect().contains(event.position().toPoint()):
            self.show_toolbar()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.reset_size()

    def wheelEvent(self, event):
        steps = event.pixelDelta().y() / 60 if not event.pixelDelta().isNull() else event.angleDelta().y() / 120
        if not steps:
            event.accept()
            return
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.setWindowOpacity(max(.2, min(1, self.windowOpacity() + steps * .05)))
        else:
            self.smooth_zoom(steps, event.globalPosition().toPoint())
        event.accept()

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu.addAction("编辑标注…", self.open_editor)
        menu.addAction("复制图片（含标注）", self.copy_image)
        menu.addAction("另存为 PNG…", self.save_image)
        menu.addSeparator()
        menu.addAction("左旋转 90°", self.rotate_left)
        menu.addAction("右旋转 90°", self.rotate_right)
        menu.addAction("恢复原始大小", self.reset_size)
        menu.addAction("恢复不透明", lambda: self.setWindowOpacity(1))
        menu.addSeparator()
        menu.addAction("收起大图" if self.shelf_managed else "关闭此贴图", self.close)
        if self.shelf_managed:
            menu.addAction("删除此截图…", self.request_discard)
        menu.exec(event.globalPos())

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)

    def annotation_document(self):
        if self.document is None:
            from .annotations import AnnotationDocument
            self.document = AnnotationDocument(self.source, self)
            self.document.changed.connect(self.annotation_changed)
        return self.document

    def annotation_changed(self):
        self.update()
        self.image_changed.emit()

    def clear_image_cache(self):
        self.image_version = object()
        self._rotated = None
        self._thumbnail = None

    def thumbnail(self, bounds):
        if self._thumbnail is None or self._thumbnail_bounds != bounds:
            target = bounds.transposed() if self.rotation % 180 else bounds
            size = self.source.size().scaled(target, Qt.AspectRatioMode.KeepAspectRatio)
            size = size.expandedTo(QSize(1, 1))
            if self.document is not None and self.document.annotations:
                image = self.document.render_at(size)
            else:
                image = self.source.scaled(size, Qt.AspectRatioMode.IgnoreAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation)
            self._thumbnail = image.transformed(QTransform().rotate(self.rotation)) if self.rotation else image
            self._thumbnail_bounds = QSize(bounds)
        return self._thumbnail

    def rendered_image(self):
        if self._rotated is not None:
            return self._rotated
        image = self.document.rendered() if self.document is not None else self.source
        if self.rotation:
            self._rotated = image.transformed(QTransform().rotate(self.rotation))
            return self._rotated
        return image

    def open_editor(self):
        if self.editor is None:
            from .editor import AnnotationEditor
            self.editor = AnnotationEditor(self.annotation_document(), self)
            self.editor.finished.connect(self.editor_finished)
        if not self.editor.isVisible():
            self._restore_preview_after_editing = self.isVisible()
        self.hide()
        self.editor.showNormal()
        self.editor.raise_()
        self.editor.activateWindow()

    def editor_finished(self):
        if self._restore_preview_after_editing and not self._discarding:
            self.show()
        self._restore_preview_after_editing = False

    def copy_image(self):
        QApplication.clipboard().setPixmap(self.rendered_image())
        self.changed.emit()

    def save_to(self, path):
        return self.rendered_image().save(str(path), "PNG")

    def save_image(self):
        filename = datetime.now().strftime("capturew-%Y%m%d-%H%M%S.png")
        parent = self.editor if self.editor is not None and self.editor.isVisible() else self
        dialog = QFileDialog(parent, "保存图片（含标注）")
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setNameFilter("PNG 图片 (*.png)")
        dialog.setDefaultSuffix("png")
        dialog.selectFile(filename)
        if dialog.exec():
            path = dialog.selectedFiles()[0]
            if not self.save_to(path):
                QMessageBox.warning(self, "保存失败", "无法写入图片，请检查目标位置是否可写。")

    def confirm_discard(self):
        dialog = QMessageBox(self)
        dialog.setWindowTitle("删除截图")
        dialog.setIcon(QMessageBox.Icon.Question)
        dialog.setText("确认删除这张悬挂截图？")
        dialog.setInformativeText("未保存的图片将从内存中移除，已保存的文件不会被删除。")
        dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        dialog.button(QMessageBox.StandardButton.Yes).setText("确认删除")
        dialog.button(QMessageBox.StandardButton.Yes).setObjectName("confirmDelete")
        dialog.button(QMessageBox.StandardButton.No).setText("取消")
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        dialog.setEscapeButton(QMessageBox.StandardButton.No)
        dialog.setStyleSheet("QMessageBox { background: #f8fafc; }"
                             "QLabel { color: #172b3b; background: transparent; font-size: 14px; }"
                             "QLabel#qt_msgbox_informativelabel { color: #475569; font-size: 13px; }"
                             "QDialogButtonBox { background: transparent; }"
                             "QPushButton { color: #172b3b; background: #e5edf5; border: 1px solid #9aaabd;"
                             " border-radius: 6px; padding: 9px 18px; min-width: 72px; }"
                             "QPushButton:hover { background: #d5e1ef; }"
                             "QPushButton:default { border: 2px solid #2563eb; }"
                             "QPushButton#confirmDelete { color: white; background: #bc3446; border-color: #a92c3d; }"
                             "QPushButton#confirmDelete:hover { background: #a92c3d; }")
        answer = dialog.exec()
        dialog.deleteLater()
        return answer == QMessageBox.StandardButton.Yes

    def request_discard(self):
        if self.confirm_discard():
            self.discard()
            return True
        return False

    def discard(self):
        self._discarding = True
        self.close()

    def closeEvent(self, event):
        self._rotated = None
        if self.document is not None:
            self.document.release_composite()
        if self.editor is not None:
            self.editor.hide()
            if self._discarding or not self.shelf_managed:
                self.editor.detach_document()
                self.editor.deleteLater()
        self.zoom_animation.stop()
        self._zoom_target = self.scale
        if self.shelf_managed and not self._discarding:
            self.hide()
            event.ignore()
            return
        self.closed.emit(self)
        event.accept()
