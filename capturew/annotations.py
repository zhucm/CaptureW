"""Editable annotation objects in original-image pixel coordinates."""

from dataclasses import dataclass
import math

from PySide6.QtCore import QObject, QPointF, QRectF, QSignalBlocker, QSizeF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPainterPathStroker, QPen, QPixmap, QPolygonF, QTextCursor
from PySide6.QtWidgets import QGraphicsItem, QGraphicsObject, QGraphicsScene, QGraphicsTextItem


DASH_KINDS = ("line", "ellipse", "rectangle", "brush", "highlight")


@dataclass(frozen=True)
class Drawing:
    """Value types only, safe to replay on a worker-owned QImage."""
    kind: str
    pen: QPen
    path: QPainterPath | None = None
    rect: QRectF | None = None
    text: str = ""
    font: QFont | None = None
    mosaic: QImage | None = None

    def draw(self, painter):
        painter.setPen(self.pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if self.kind == "text":
            painter.setFont(self.font)
            painter.setPen(self.pen.color())
            painter.drawText(self.rect.adjusted(3, 0, -3, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, self.text)
        elif self.kind == "mosaic":
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
            painter.setClipPath(self.path)
            painter.drawImage(self.rect, self.mosaic)
            painter.restore()
        elif self.kind == "arrow":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self.pen.color())
            painter.drawPath(self.path)
        else:
            painter.drawPath(self.path)


class InlineText(QGraphicsTextItem):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.setPos(3, 0)
        self.document().setDocumentMargin(0)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextEditorInteraction)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemAcceptsInputMethod, True)
        self.document().contentsChanged.connect(lambda: owner.set_text(self.toPlainText()))
        self.hide()

    def paint(self, painter, option, widget=None):
        if not self.owner.exporting:
            super().paint(painter, option, widget)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.owner.finish_editing()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.owner.finish_editing()
            event.accept()
        else:
            super().keyPressEvent(event)


class AnnotationItem(QGraphicsObject):
    edited = Signal()
    edit_text_requested = Signal(object)
    editing_finished = Signal(object)

    def __init__(self, kind, rect, color, width=4, font_size=28, text="", points=None, dashed=False):
        super().__init__()
        self.kind = kind
        self.color = QColor(color)
        self.line_width = float(width)
        self.dashed = bool(dashed)
        self.font_size = int(font_size)
        self.text = text
        self.points = points or [QPointF(0, 0), QPointF(1, 1)]
        self.size = QSizeF(max(1, rect.width()), max(1, rect.height()))
        self.exporting = False
        self._resizing = False
        self.inline = None
        self.editing = False
        self.mosaic_source = None
        self.set_stroke(None)
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
                      | QGraphicsItem.GraphicsItemFlag.ItemIsMovable
                      | QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setPos(rect.topLeft())
        if kind == "text":
            self.update_text_size()

    def font(self):
        font = QFont("Microsoft YaHei UI")
        font.setPixelSize(self.font_size)
        return font

    def update_text_size(self):
        metrics = QFontMetricsF(self.font())
        lines = self.text.split("\n")
        self.prepareGeometryChange()
        self.size = QSizeF(max(12, max(metrics.horizontalAdvance(line) for line in lines) + 8),
                           max(12, metrics.lineSpacing() * len(lines) + 4))

    def rect(self):
        return QRectF(QPointF(), self.size)

    def boundingRect(self):
        padding = max(22, self.line_width / 2 + 2)
        if self.kind == "arrow":
            padding = max(padding, self.line_width * 2.5, 14)
        return self.rect().adjusted(-padding, -padding, padding, padding)

    def set_stroke(self, path):
        self._stroke = path
        self._mask = None

    def path(self):
        if self._stroke is not None:
            return self._stroke
        path = QPainterPath()
        if self.kind == "rectangle":
            path.addRect(self.rect())
        elif self.kind == "ellipse":
            path.addEllipse(self.rect())
        elif self.kind == "text":
            path.addRect(self.rect())
        elif self.kind == "arrow":
            start = QPointF(self.points[0].x() * self.size.width(), self.points[0].y() * self.size.height())
            end = QPointF(self.points[-1].x() * self.size.width(), self.points[-1].y() * self.size.height())
            delta = end - start
            length = math.hypot(delta.x(), delta.y())
            if length < .01:
                return path
            direction = delta / length
            normal = QPointF(-direction.y(), direction.x())
            head = min(max(12, self.line_width * 4), length * .45)
            neck = end - direction * head
            tail = min(self.line_width * .12, length * .02)
            shaft = min(self.line_width * .55, head * .2)
            path.addPolygon(QPolygonF([start + normal * tail, neck + normal * shaft,
                                       neck + normal * (head * .45), end,
                                       neck - normal * (head * .45), neck - normal * shaft,
                                       start - normal * tail]))
            path.closeSubpath()
        else:
            points = [QPointF(p.x() * self.size.width(), p.y() * self.size.height()) for p in self.points]
            path.moveTo(points[0])
            for point in points[1:]:
                path.lineTo(point)
            if self.kind in ("brush", "highlight", "mosaic"):
                self._stroke = path
        return path

    def mosaic_mask(self):
        if self._mask is not None:
            return self._mask
        stroke = QPainterPathStroker()
        stroke.setWidth(self.line_width)
        stroke.setCapStyle(Qt.PenCapStyle.RoundCap)
        stroke.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        path = self.path()
        result = stroke.createStroke(path)
        if path.length() < .01:
            result.addEllipse(path.currentPosition(),
                              self.line_width / 2, self.line_width / 2)
        self._mask = result
        return result

    def shape(self):
        if self.kind == "mosaic":
            result = self.mosaic_mask()
        else:
            path = self.path()
            stroke = QPainterPathStroker()
            stroke.setWidth(max(12, self.line_width))
            result = stroke.createStroke(path)
            if self.kind in ("text", "rectangle", "ellipse", "arrow"):
                result = path.united(result)
        if self.isSelected():
            handle = QPainterPath()
            handle.addRect(self.handle_rect())
            result = result.united(handle)
        return result

    def handle_rect(self):
        views = self.scene().views() if self.scene() else []
        zoom = views[0].transform().m11() if views else 1
        side = max(10, 10 / max(.25, zoom))
        return QRectF(self.size.width() - side / 2, self.size.height() - side / 2, side, side)

    def drawing(self):
        color = QColor(self.color)
        if self.kind == "highlight":
            color.setAlpha(85)
        style = Qt.PenStyle.DashLine if self.kind in DASH_KINDS and self.dashed else Qt.PenStyle.SolidLine
        cap = Qt.PenCapStyle.FlatCap if self.kind == "line" else Qt.PenCapStyle.RoundCap
        pen = QPen(color, self.line_width, style, cap, Qt.PenJoinStyle.RoundJoin)
        if self.kind == "mosaic":
            rect = self.scene().sceneRect().translated(-self.pos())
            return Drawing(self.kind, pen, QPainterPath(self.mosaic_mask()), rect, mosaic=QImage(self.mosaic_source))
        if self.kind == "text":
            return Drawing(self.kind, pen, rect=self.rect(), text=self.text, font=self.font())
        return Drawing(self.kind, pen, QPainterPath(self.path()))

    def paint(self, painter, option, widget=None):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.editing or self.exporting:
            self.drawing().draw(painter)
        if self.isSelected() and not self.exporting:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#167fd3"), 1, Qt.PenStyle.DashLine))
            painter.drawRect(self.rect())
            painter.fillRect(self.handle_rect(), QColor("#167fd3"))
        painter.restore()

    def set_style(self, color=None, width=None, font_size=None, dashed=None):
        self.prepareGeometryChange()
        if color is not None:
            self.color = QColor(color)
        if width is not None:
            self.line_width = float(width)
            self._mask = None
        if dashed is not None:
            self.dashed = bool(dashed)
        if font_size is not None:
            self.font_size = int(font_size)
            if self.kind == "text":
                self.update_text_size()
        if self.inline is not None:
            with QSignalBlocker(self.inline.document()):
                self.inline.setFont(self.font())
                self.inline.setDefaultTextColor(self.color)
        self.update()
        self.edited.emit()

    def set_text(self, text):
        self.text = text
        if self.inline is not None and self.inline.toPlainText() != text:
            with QSignalBlocker(self.inline.document()):
                self.inline.setPlainText(text)
        self.update_text_size()
        self.update()
        self.edited.emit()

    def begin_editing(self):
        if self.kind != "text":
            return
        if self.inline is None:
            self.inline = InlineText(self)
        with QSignalBlocker(self.inline.document()):
            self.inline.setFont(self.font())
            self.inline.setDefaultTextColor(self.color)
            self.inline.setPlainText(self.text)
        self.editing = True
        self.setSelected(True)
        self.inline.show()
        self.inline.setFocus(Qt.FocusReason.MouseFocusReason)
        cursor = self.inline.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.inline.setTextCursor(cursor)
        self.update()

    def finish_editing(self):
        if self.editing:
            self.editing = False
            self.inline.clearFocus()
            self.inline.hide()
            self.update()
            self.editing_finished.emit(self)

    def resize_to(self, size):
        self.prepareGeometryChange()
        self.set_stroke(None)
        if self.kind in ("arrow", "line"):
            if self.points[0].y() == self.points[-1].y() and size.height() > 4:
                self.points[-1] = QPointF(self.points[-1].x(), 1)
            if self.points[0].x() == self.points[-1].x() and size.width() > 4:
                self.points[-1] = QPointF(1, self.points[-1].y())
        self.size = QSizeF(max(4, size.width()), max(4, size.height()))
        self.update()
        self.edited.emit()

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            self.edited.emit()
        return super().itemChange(change, value)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.isSelected() and self.handle_rect().contains(event.pos()):
            self._resizing = True
            self._start_size = QSizeF(self.size)
            self._start_font_size = self.font_size
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._resizing:
            if self.kind == "text":
                ratio = max(event.pos().x() / self._start_size.width(), event.pos().y() / self._start_size.height())
                self.set_style(font_size=max(8, min(200, round(self._start_font_size * ratio))))
            else:
                self.resize_to(QSizeF(event.pos().x(), event.pos().y()))
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._resizing:
            self._resizing = False
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if self.kind == "text":
            self.edit_text_requested.emit(self)
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)


class AnnotationDocument(QObject):
    changed = Signal()
    edit_text_requested = Signal(object)

    def __init__(self, original, parent=None):
        super().__init__(parent)
        self.original = QPixmap(original)
        self.original.setDevicePixelRatio(1)
        self.scene = QGraphicsScene(self)
        self.scene.setSceneRect(QRectF(self.original.rect()))
        background = self.scene.addPixmap(self.original)
        background.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        background.setZValue(-1000000)
        background.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.annotations = []
        self._composite = None
        self._mosaic = None

    def release_composite(self):
        self._composite = None

    def invalidate(self):
        self.release_composite()
        self.changed.emit()

    def add(self, kind, rect, color="#ee526b", width=4, font_size=28, text="", points=None, dashed=False):
        item = AnnotationItem(kind, rect, color, width, font_size, text, points, dashed)
        if kind == "mosaic":
            if self._mosaic is None:
                small = self.original.scaled(max(1, self.original.width() // 10),
                                             max(1, self.original.height() // 10),
                                             Qt.AspectRatioMode.IgnoreAspectRatio,
                                             Qt.TransformationMode.SmoothTransformation)
                self._mosaic = small.toImage()
            item.mosaic_source = self._mosaic
        item.edited.connect(self.invalidate)
        item.edit_text_requested.connect(self.edit_text_requested.emit)
        item.editing_finished.connect(self.text_finished)
        item.setZValue(len(self.annotations) + 1)
        self.scene.addItem(item)
        self.annotations.append(item)
        self.invalidate()
        return item

    def remove(self, item):
        if item in self.annotations:
            self.annotations.remove(item)
            if item.kind == "mosaic" and not any(other.kind == "mosaic" for other in self.annotations):
                self._mosaic = None
            item.finish_editing()
            self.scene.removeItem(item)
            item.deleteLater()
            self.invalidate()

    def text_finished(self, item):
        if not item.text.strip():
            self.remove(item)

    def finish_text_edits(self):
        for item in list(self.annotations):
            item.finish_editing()

    def render_at(self, size):
        result = QPixmap(size)
        result.fill(Qt.GlobalColor.transparent)
        for item in self.annotations:
            item.exporting = True
        painter = QPainter(result)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        try:
            self.scene.render(painter, QRectF(result.rect()), self.scene.sceneRect(),
                              Qt.AspectRatioMode.IgnoreAspectRatio)
        finally:
            painter.end()
            for item in self.annotations:
                item.exporting = False
        return result

    def rendered(self):
        if not self.annotations:
            return self.original
        if self._composite is None:
            self._composite = self.render_at(self.original.size())
        return self._composite
