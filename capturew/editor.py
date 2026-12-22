"""Graphics-scene annotation editor; zoom is independent of image pixels."""

from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, QSize, QSizeF, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QApplication, QButtonGroup, QColorDialog, QDialog, QFrame, QGraphicsView, QHBoxLayout,
                               QLabel, QLayout, QLineEdit, QPushButton, QScrollArea, QSpinBox, QStyle, QStyleOptionSpinBox,
                               QToolButton, QVBoxLayout, QWidget)

from .annotations import AnnotationItem, DASH_KINDS


TOOLS = [("select", "选择 / 移动"), ("line", "直线"), ("ellipse", "圆"),
         ("rectangle", "矩形"), ("text", "文字"), ("arrow", "箭头"), ("brush", "涂抹"), ("highlight", "荧光笔"),
         ("mosaic", "马赛克"), ("picker", "取色（点击图片，Esc 取消）")]


def tool_icon(kind, color="#edf4f9"):
    pixmap = QPixmap(48, 48)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(2, 2)
    painter.setPen(QPen(QColor(color), 1.7, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    path = QPainterPath()
    if kind == "select":
        for index, point in enumerate([(5, 3), (6, 19), (10, 15), (13, 21), (16, 19), (13, 13), (19, 12)]):
            path.moveTo(*point) if index == 0 else path.lineTo(*point)
        path.closeSubpath()
    elif kind == "text":
        path.moveTo(5, 5)
        path.lineTo(19, 5)
        path.moveTo(12, 5)
        path.lineTo(12, 20)
    elif kind in ("line", "dashed"):
        if kind == "dashed":
            painter.setPen(QPen(QColor(color), 1.7, Qt.PenStyle.DashLine))
        path.moveTo(4, 19)
        path.lineTo(20, 5)
    elif kind == "ellipse":
        path.addEllipse(QRectF(4, 4, 16, 16))
    elif kind == "rectangle":
        path.addRect(QRectF(4, 5, 16, 14))
    elif kind == "arrow":
        path.moveTo(4, 20)
        path.lineTo(13, 7)
        path.lineTo(10, 6)
        path.lineTo(21, 3)
        path.lineTo(18, 14)
        path.lineTo(17, 11)
        path.closeSubpath()
        painter.setBrush(QColor("#edf4f9"))
        painter.setPen(Qt.PenStyle.NoPen)
    elif kind == "brush":
        path.moveTo(5, 19)
        path.cubicTo(1, 9, 12, 4, 11, 12)
        path.cubicTo(10, 22, 19, 18, 20, 5)
    elif kind == "highlight":
        path.moveTo(7, 15)
        path.lineTo(15, 4)
        path.lineTo(20, 8)
        path.lineTo(12, 19)
        path.closeSubpath()
        path.moveTo(7, 15)
        path.lineTo(5, 20)
        path.lineTo(10, 19)
        painter.fillRect(QRectF(3, 21, 18, 2), QColor("#f5d44c"))
    elif kind == "mosaic":
        for row in range(3):
            for column in range(3):
                shade = QColor(color)
                shade.setAlpha(255 if (row + column) % 2 == 0 else 90)
                painter.fillRect(QRectF(4 + column * 6, 4 + row * 6, 5, 5), shade)
    elif kind == "picker":
        path.moveTo(5, 15)
        path.lineTo(14, 6)
        path.lineTo(18, 10)
        path.lineTo(9, 19)
        path.lineTo(4, 20)
        path.closeSubpath()
        path.moveTo(12, 5)
        path.lineTo(19, 12)
        path.moveTo(16, 7)
        path.lineTo(19, 4)
        path.lineTo(21, 6)
        path.lineTo(18, 9)
    elif kind == "fit":
        for x, y, dx, dy in [(4, 4, 1, 1), (20, 4, -1, 1), (4, 20, 1, -1), (20, 20, -1, -1)]:
            path.moveTo(x, y + dy * 5)
            path.lineTo(x, y)
            path.lineTo(x + dx * 5, y)
        path.addRect(QRectF(8, 8, 8, 8))
    elif kind == "palette":
        path.moveTo(20, 13)
        path.cubicTo(24, 5, 13, 1, 7, 5)
        path.cubicTo(-1, 10, 3, 22, 12, 21)
        path.cubicTo(17, 20, 10, 16, 15, 14)
        path.cubicTo(17, 13, 19, 15, 20, 13)
        path.closeSubpath()
        for x, y in [(8, 9), (13, 7), (18, 9), (6, 14)]:
            painter.setBrush(QColor(color))
            painter.drawEllipse(QPointF(x, y), .7, .7)
        painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(path)
    painter.end()
    return QIcon(pixmap)


class AnnotationView(QGraphicsView):
    tool_changed = Signal(str)
    text_requested = Signal(QPointF)
    color_picked = Signal(QColor)
    color_previewed = Signal(QColor)

    def __init__(self, document, parent=None):
        super().__init__(document.scene, parent)
        self.document = document
        self.tool = "select"
        self.color = QColor("#ee526b")
        self.line_width = 10
        self.dashed = False
        self.font_size = 28
        self._drawing = None
        self._start = QPointF()
        self._points = []
        self._stroke = QPainterPath()
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing
                            | QPainter.RenderHint.SmoothPixmapTransform)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setBackgroundBrush(QColor("#101922"))
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setMouseTracking(True)

    def set_tool(self, tool):
        self.document.finish_text_edits()
        self.tool = tool
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag if tool == "select" else QGraphicsView.DragMode.NoDrag)
        self.viewport().setCursor(Qt.CursorShape.ArrowCursor if tool == "select" else Qt.CursorShape.CrossCursor)
        self.tool_changed.emit(tool)

    def image_point(self, point):
        rect = self.sceneRect()
        return QPointF(max(rect.left(), min(rect.right(), point.x())),
                       max(rect.top(), min(rect.bottom(), point.y())))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            if self._drawing is not None:
                self.document.remove(self._drawing)
                self._drawing = None
                self._points.clear()
                self._stroke.clear()
            self.set_tool("select")
            event.accept()
            return
        point = self.mapToScene(event.position().toPoint())
        focus = self.scene().focusItem()
        if focus is not None and hasattr(focus, "owner"):
            if self.tool == "text" and focus.contains(focus.mapFromScene(point)):
                super().mousePressEvent(event)
                return
            if not focus.contains(focus.mapFromScene(point)):
                focus.owner.finish_editing()
        if self.tool == "select" or event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        if not self.sceneRect().contains(point):
            return
        if self.tool == "picker":
            self.color_picked.emit(self.sample_color(point))
            event.accept()
            return
        self.scene().clearSelection()
        if self.tool == "text":
            self.text_requested.emit(point)
            return
        self._start = point
        self._points = [point]
        self._stroke = QPainterPath(point)
        width = max(18, self.line_width) if self.tool == "highlight" else self.line_width
        self._drawing = self.document.add(self.tool, QRectF(point, QSizeF(1, 1)), self.color, width,
                                          dashed=self.dashed if self.tool in DASH_KINDS else False)
        event.accept()

    def update_drawing(self, point, modifiers=Qt.KeyboardModifier.NoModifier):
        point = self.image_point(point)
        kind = self._drawing.kind
        if modifiers & Qt.KeyboardModifier.ShiftModifier and kind in ("ellipse", "rectangle"):
            delta = point - self._start
            side = min(abs(delta.x()), abs(delta.y()))
            point = self.image_point(self._start + QPointF(side if delta.x() >= 0 else -side,
                                                         side if delta.y() >= 0 else -side))
        item = self._drawing
        freehand = kind in ("brush", "highlight", "mosaic")
        if freehand:
            if (point - self._points[-1]).manhattanLength() >= .5:
                self._points.append(point)
                self._stroke.lineTo(point)
            bounds = self._stroke.controlPointRect()
        else:
            bounds = QRectF(self._start, point).normalized()
        width = max(1, bounds.width())
        height = max(1, bounds.height())
        with QSignalBlocker(item):
            item.setPos(bounds.topLeft())
        item.prepareGeometryChange()
        item.size = QSizeF(width, height)
        if freehand:
            item.set_stroke(self._stroke.translated(-bounds.topLeft()))
        elif kind in ("line", "arrow"):
            item.points = [QPointF((p.x() - bounds.left()) / width, (p.y() - bounds.top()) / height)
                           for p in (self._start, point)]
        self._drawing.update()
        self._drawing.edited.emit()

    def sample_color(self, point):
        image = self.document.rendered().toImage()
        x = max(0, min(image.width() - 1, int(point.x())))
        y = max(0, min(image.height() - 1, int(point.y())))
        return image.pixelColor(x, y)

    def mouseMoveEvent(self, event):
        if self.tool == "picker":
            point = self.mapToScene(event.position().toPoint())
            if self.sceneRect().contains(point):
                self.color_previewed.emit(self.sample_color(point))
            event.accept()
        elif self._drawing is not None:
            self.update_drawing(self.mapToScene(event.position().toPoint()), event.modifiers())
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._drawing is not None and event.button() == Qt.MouseButton.LeftButton:
            self.update_drawing(self.mapToScene(event.position().toPoint()), event.modifiers())
            item = self._drawing
            if item.kind in ("brush", "highlight", "mosaic"):
                # Normalize once for later resizing, after the last pointer sample.
                origin = item.pos()
                item.points = [QPointF((p.x() - origin.x()) / item.size.width(),
                                       (p.y() - origin.y()) / item.size.height()) for p in self._points]
                self._stroke.clear()
                self._points.clear()
            self._drawing = None
            if max(item.size.width(), item.size.height()) < 3 and item.kind != "mosaic":
                self.document.remove(item)
            else:
                item.setSelected(True)
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.tool == "picker":
            self.set_tool("select")
            event.accept()
        else:
            super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        event.accept()

    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120
        if steps:
            factor = 1.15 ** steps
            if .03 <= self.transform().m11() * factor <= 16:
                self.scale(factor, factor)
        event.accept()


class AnnotationEditor(QDialog):
    def __init__(self, document, pin):
        super().__init__(None, Qt.WindowType.Window)
        self.document = document
        self.pin = pin
        self.setWindowTitle("CaptureW · 可编辑标注")
        self.resize(1080, 760)
        self.setMinimumSize(720, 460)
        self.setStyleSheet("QDialog { background: #14212d; }"
                           "QLabel { color: #dce7ef; background: transparent; }"
                           "QPushButton, QToolButton { background: #24394b; color: #edf4f9; border: 1px solid #40556a;"
                           " border-radius: 5px; padding: 7px 10px; }"
                           "QToolButton:checked { background: #3a7569; border-color: #83e0bd; }"
                           "QPushButton:hover, QToolButton:hover { background: #36536a; }"
                           "QPushButton:disabled { color: #8394a2; }"
                           "QSpinBox { background: #223648; color: #f1f6fa; padding: 4px; border: 1px solid #50677c; }"
                           "QTextEdit, QPlainTextEdit, QLineEdit { background: #223648; color: #f1f6fa; border: 1px solid #50677c; }"
                           "QGraphicsView { border: 1px solid #3a5064; }")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 12)
        tools = QHBoxLayout()
        self.group = QButtonGroup(self)
        self.buttons = {}
        self.view = AnnotationView(document, self)
        for kind, label in TOOLS:
            button = QToolButton()
            button.setIcon(tool_icon(kind))
            button.setIconSize(QSize(24, 24))
            button.setFixedSize(44, 40)
            button.setToolTip(label)
            button.setAccessibleName(label)
            button.setCheckable(True)
            button.setProperty("tool", kind)
            self.group.addButton(button)
            tools.addWidget(button)
            self.buttons[kind] = button
        self.picked_color = QLineEdit()
        self.picked_color.setReadOnly(True)
        metrics = self.picked_color.fontMetrics()
        hex_width = max(metrics.horizontalAdvance(char) for char in "0123456789ABCDEF") * 6
        self.picked_color.setFixedWidth(metrics.horizontalAdvance("#") + hex_width + 8)
        self.picked_color.setMinimumHeight(30)
        self.picked_color.setPlaceholderText("#RRGGBB")
        self.picked_color.setAccessibleName("提取的颜色值")
        self.picked_color.setToolTip("从图片提取的十六进制颜色值")
        tools.addWidget(self.picked_color)
        self.view.color_picked.connect(self.show_picked_color)
        self.view.color_picked.connect(self.apply_color)
        self.view.color_picked.connect(lambda color: QApplication.clipboard().setText(color.name().upper()))
        self.view.color_previewed.connect(self.show_picked_color)
        self.buttons["select"].setChecked(True)
        self.group.buttonClicked.connect(lambda button: self.view.set_tool(button.property("tool")))
        self.view.tool_changed.connect(self.tool_changed)
        fit = QToolButton()
        fit.setIcon(tool_icon("fit"))
        fit.setIconSize(QSize(24, 24))
        fit.setFixedSize(44, 40)
        fit.setToolTip("适应窗口")
        fit.setAccessibleName("适应窗口")
        fit.clicked.connect(self.fit_image)
        separator = QFrame()
        separator.setFrameShape(QFrame.Shape.VLine)
        separator.setFixedHeight(28)
        separator.setStyleSheet("color: #50677c;")
        tools.addWidget(separator)
        properties = QHBoxLayout()
        self.color_button = QToolButton()
        self.color_button.setIconSize(QSize(24, 24))
        self.color_button.setFixedSize(44, 40)
        self.color_button.setAccessibleName("标注颜色")
        self.color_button.clicked.connect(self.choose_color)
        properties.addWidget(self.color_button)
        properties.addWidget(QLabel("线宽"))
        self.width_spin = QSpinBox()
        self.width_spin.setRange(1, 100)
        self.width_spin.setValue(10)
        self.width_spin.valueChanged.connect(self.change_width)
        properties.addWidget(self.width_spin)
        properties.addWidget(QLabel("字号"))
        self.font_spin = QSpinBox()
        self.font_spin.setRange(8, 200)
        self.font_spin.setToolTip("字号（像素）")
        self.font_spin.setValue(28)
        self.font_spin.valueChanged.connect(self.change_font)
        properties.addWidget(self.font_spin)
        self.dash_button = QToolButton()
        self.dash_button.setIcon(tool_icon("dashed"))
        self.dash_button.setIconSize(QSize(22, 22))
        self.dash_button.setFixedSize(36, 34)
        self.dash_button.setCheckable(True)
        self.dash_button.setToolTip("虚线（直线、圆、矩形、涂抹、荧光笔；取消为实线）")
        self.dash_button.setAccessibleName("虚线")
        self.dash_button.toggled.connect(self.change_dash)
        properties.addWidget(self.dash_button)
        tools.addLayout(properties)
        tools.addStretch()
        tools.addWidget(fit)
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        toolbar = QWidget()
        toolbar.setObjectName("annotationToolbar")
        toolbar.setStyleSheet("QWidget#annotationToolbar { background: #14212d; }")
        toolbar.setLayout(tools)
        toolbar.setMinimumWidth(tools.sizeHint().width())
        toolbar_scroll = QScrollArea()
        toolbar_scroll.setWidget(toolbar)
        toolbar_scroll.setWidgetResizable(True)
        toolbar_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        toolbar_scroll.setFixedHeight(40 + toolbar_scroll.horizontalScrollBar().sizeHint().height() + 2)
        toolbar_scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        layout.addWidget(toolbar_scroll)
        for spin in (self.width_spin, self.font_spin):
            spin.ensurePolished()
            option = QStyleOptionSpinBox()
            spin.initStyleOption(option)
            option.rect.setWidth(200)
            edit = spin.style().subControlRect(QStyle.ComplexControl.CC_SpinBox, option,
                                               QStyle.SubControl.SC_SpinBoxEditField, spin)
            digits = max(spin.fontMetrics().horizontalAdvance(char) for char in "0123456789") * 3
            spin.setFixedWidth(200 - edit.width() + digits + 8)
        toolbar.setMinimumWidth(tools.sizeHint().width())
        layout.addWidget(self.view, 1)
        footer = QHBoxLayout()
        hint = QLabel("右键恢复选择 · 双击文字编辑 · Delete 删除 · 右下角缩放 · Shift 画正圆/正方形")
        hint.setWordWrap(True)
        footer.addWidget(hint, 1)
        copy = QPushButton("复制图片")
        copy.clicked.connect(pin.copy_image)
        footer.addWidget(copy)
        save = QPushButton("保存 PNG")
        save.clicked.connect(pin.save_image)
        footer.addWidget(save)
        done = QPushButton("完成")
        done.clicked.connect(self.close)
        footer.addWidget(done)
        layout.addLayout(footer)
        self.view.text_requested.connect(self.add_text)
        document.edit_text_requested.connect(self.edit_text)
        document.scene.selectionChanged.connect(self.sync_selection)
        document.changed.connect(self.sync_selection)
        self._fitted = False
        self._detached = False
        self.sync_selection()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Delete and not any(item.editing for item in self.document.annotations):
            self.remove_selected()
            event.accept()
        else:
            super().keyPressEvent(event)

    def show_picked_color(self, color):
        if self.picked_color.text() == color.name().upper():
            return
        self.picked_color.setText(color.name().upper())
        text = "#15212d" if color.lightness() > 140 else "#ffffff"
        self.picked_color.setStyleSheet(f"background: {color.name()}; color: {text}; border: 1px solid #8b9bab;")

    def selected(self):
        return [item for item in self.document.scene.selectedItems() if isinstance(item, AnnotationItem)]

    def tool_changed(self, tool):
        self.buttons[tool].setChecked(True)
        if tool not in ("select", "picker"):
            self.document.scene.clearSelection()
        if tool == "highlight" and self.width_spin.value() < 18:
            self.width_spin.setValue(18)
        self.sync_selection()

    def sync_selection(self):
        selected = self.selected()
        item = selected[0] if selected else None
        if item:
            with QSignalBlocker(self.width_spin), QSignalBlocker(self.font_spin):
                self.width_spin.setValue(round(item.line_width))
                self.font_spin.setValue(item.font_size)
            self.view.color = QColor(item.color)
            self.view.line_width = item.line_width
            self.view.font_size = item.font_size
            if item.kind in DASH_KINDS:
                self.view.dashed = item.dashed
                with QSignalBlocker(self.dash_button):
                    self.dash_button.setChecked(item.dashed)
        self.dash_button.setEnabled(self.view.tool in DASH_KINDS or any(item.kind in DASH_KINDS for item in selected))
        self.update_color_button()

    def update_color_button(self):
        color = self.view.color
        if getattr(self, "_button_color", None) == color:
            return
        self._button_color = QColor(color)
        text = "#15212d" if color.lightness() > 140 else "#ffffff"
        self.color_button.setIcon(tool_icon("palette", text))
        self.color_button.setToolTip(f"标注颜色（{color.name()}）")
        self.color_button.setStyleSheet(f"background: {color.name()}; border: 1px solid #8b9bab; padding: 0;")

    def choose_color(self):
        color = QColorDialog.getColor(self.view.color, self, "标注颜色")
        if color.isValid():
            self.apply_color(color)

    def apply_color(self, color):
        self.view.color = QColor(color)
        self.view.color.setAlpha(255)
        for item in self.selected():
            item.set_style(color=self.view.color)
        self.update_color_button()

    def change_width(self, width):
        self.view.line_width = width
        for item in self.selected():
            if item.kind != "text":
                item.set_style(width=width)

    def change_dash(self, dashed):
        self.view.dashed = dashed
        for item in self.selected():
            if item.kind in DASH_KINDS:
                item.set_style(dashed=dashed)

    def change_font(self, size):
        self.view.font_size = size
        for item in self.selected():
            if item.kind == "text":
                item.set_style(font_size=size)

    def add_text(self, point):
        for item in self.document.scene.items(point):
            if isinstance(item, AnnotationItem) and item.kind == "text":
                self.edit_text(item)
                return
        item = self.document.add("text", QRectF(point, QSizeF(1, 1)), self.view.color,
                                 font_size=self.font_spin.value())
        self.edit_text(item)

    def edit_text(self, item):
        if self.view.tool != "text":
            self.view.set_tool("select")
        self.document.scene.clearSelection()
        self.view.setFocus(Qt.FocusReason.MouseFocusReason)
        item.begin_editing()
        self.sync_selection()

    def remove_selected(self):
        for item in self.selected():
            self.document.remove(item)

    def fit_image(self):
        self.view.fitInView(self.document.scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
        self._fitted = True

    def showEvent(self, event):
        super().showEvent(event)
        if not self._fitted:
            self.fit_image()

    def hideEvent(self, event):
        self.document.finish_text_edits()
        super().hideEvent(event)

    def detach_document(self):
        if not self._detached:
            self.document.scene.selectionChanged.disconnect(self.sync_selection)
            self.document.changed.disconnect(self.sync_selection)
            self.document.edit_text_requested.disconnect(self.edit_text)
            self.view.setScene(None)
            self._detached = True
