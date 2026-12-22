"""A transparent clothesline of clipped screenshot thumbnails."""

import math
import random

from PySide6.QtCore import QElapsedTimer, QEasingCurve, QPoint, QPointF, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPainterPathStroker, QPen, QPixmap, QRegion, QTransform
from PySide6.QtWidgets import QApplication, QLabel, QMenu, QPushButton, QWidget


class DragHint(QWidget):
    def __init__(self, shelf):
        super().__init__(shelf, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.image = QPixmap()

    def present(self, image, bounds):
        geometry = QRectF(self.parentWidget().mapToGlobal(bounds.topLeft()), bounds.size()).toAlignedRect()
        if self.isVisible() and self.image.cacheKey() == image.cacheKey() and self.geometry() == geometry:
            return
        self.image = image
        self.setGeometry(geometry)
        self.update()
        if not self.isVisible():
            self.show()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.drawPixmap(0, 0, self.image)


class HideButton(QPushButton):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#ffffff"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        center = QPointF(self.width() / 2, self.height() / 2)
        painter.drawLine(center + QPointF(-4, -4), center + QPointF(4, 4))
        painter.drawLine(center + QPointF(-4, 4), center + QPointF(4, -4))


class HangingShelf(QWidget):
    hide_requested = Signal()
    CARD_WIDTH = 176
    CARD_HEIGHT = 112
    HANDLE_WIDTH = 24
    MIN_SPACING = HANDLE_WIDTH * 2
    NORMAL_SPACING = CARD_WIDTH + 26
    CLIP_ANCHOR = QPointF(0, -12)
    DELETE_DISTANCE = 80

    def __init__(self, screen):
        super().__init__(None, Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.target_screen = screen
        self.pins = []
        self.hovered = None
        self.swing = 0.0
        self.breeze_phase = 0.0
        self.positions = {}
        self.manual_positions = set()
        self.style_indices = {}
        self._next_style_index = 0
        self._pressed_pin = None
        self._press_pos = QPointF()
        self._press_delete = False
        self._dragging = False
        self._drag_drop = 0.0
        self._drag_offset_x = 0.0
        self._original_position = None
        self._original_manual = False
        self._front_pin = None
        self._pin_tethered = False
        self._pin_detached = False
        self._drag_anchor_y = 0.0
        self._detached_anchor_y = 0.0
        self._rope_dragging = False
        self._rope_anchor = .5
        self._rope_offset = 0.0
        self._rope_velocity = 0.0
        self._rope_target = 0.0
        self._rope_pointer_gap = 0.0
        self._hint_cache = {}
        self._rope_path_key = None
        self._rope_path_cache = QPainterPath()
        self._artwork = {}
        self._artwork_ratio = 0
        self._breeze_key = None
        self._painted_wind = (0.0, 0.0)
        self._pixel_hit_testing = QApplication.platformName() == "windows"
        self.drag_hint = DragHint(self)
        self.rope_clock = QElapsedTimer()
        self.rope_timer = QTimer(self)
        self.rope_timer.setInterval(16)
        self.rope_timer.timeout.connect(self.animate_rope)
        self.setWindowTitle(f"CaptureW · 照片绳 · {screen.name()}")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.winId()
        self.windowHandle().setScreen(screen)
        screen.availableGeometryChanged.connect(self.relayout)
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(1000)
        self.animation.setStartValue(-7.0)
        self.animation.setEndValue(0.0)
        self.animation.setEasingCurve(QEasingCurve.Type.OutElastic)
        self.animation.valueChanged.connect(self.animate)
        self.breeze_animation = QVariantAnimation(self)
        self.breeze_animation.setDuration(10000)
        self.breeze_animation.setStartValue(0.0)
        self.breeze_animation.setEndValue(1.0)
        self.breeze_animation.valueChanged.connect(self.animate_breeze)
        self.breeze_animation.finished.connect(self.schedule_breeze)
        self.breeze_timer = QTimer(self)
        self.breeze_timer.setSingleShot(True)
        self.breeze_timer.timeout.connect(self.start_breeze)
        self.hide_button = HideButton(self)
        self.hide_button.setAccessibleName("隐藏全部截图")
        self.hide_button.setFixedSize(28, 28)
        self.hide_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hide_button.setToolTip("隐藏全部截图（Ctrl+Alt+H），可从快捷键或托盘恢复")
        self.hide_button.setStyleSheet("QPushButton { color: #ffffff; background: #73777d; border: 2px solid #34373c;"
                                      " border-radius: 14px; padding: 0; }"
                                      "QPushButton:hover { background: #8a8e94; }")
        self.hide_button.clicked.connect(lambda: self.hide_requested.emit())
        self.hide_button.hide()
        self.control_timer = QTimer(self)
        self.control_timer.setSingleShot(True)
        self.control_timer.timeout.connect(self.hide_control_if_outside)
        self.notice = QLabel(self, Qt.WindowType.ToolTip | Qt.WindowType.WindowTransparentForInput)
        self.notice.setStyleSheet("QLabel { background: #182d3d; color: #f2f8fc; border: 1px solid #72c8a8;"
                                 " border-radius: 8px; padding: 12px 20px; font-size: 14px; }")
        self.notice_timer = QTimer(self)
        self.notice_timer.setSingleShot(True)
        self.notice_timer.timeout.connect(self.notice.hide)
        self.relayout()

    @property
    def capacity(self):
        left, right = self.placement_bounds()
        return int((right - left) / self.MIN_SPACING) + 1

    @property
    def spacing(self):
        left, right = self.placement_bounds()
        return max(self.MIN_SPACING, min(self.NORMAL_SPACING, (right - left) / max(1, len(self.pins) - 1)))

    def relayout(self, *args):
        area = self.target_screen.availableGeometry()
        height = min(area.height(), max(200, self.height())) if self.rope_timer.isActive() else 200
        self.setGeometry(area.left(), area.top(), area.width(), height)
        self._hint_cache.clear()
        self.hide_button.move((self.width() - self.hide_button.width()) // 2, 4)
        self.rebuild_mask()
        self.update()

    @staticmethod
    def smoothstep(value):
        value = max(0.0, min(1.0, value))
        return value ** 3 * (10 - 15 * value + 6 * value ** 2)

    def breeze_motion(self, offset=0):
        phase = self.breeze_phase
        if phase == 0 or phase == 1:
            return 0.0
        if phase != self._breeze_key:
            self._breeze_key = phase
            attack = self.smoothstep(phase / .25)
            decay = math.exp(-5 * self.smoothstep((phase - .3) / .7))
            settle = 1 - self.smoothstep((phase - .8) / .2)
            self._amplitude = attack * decay * settle
        return self._amplitude * math.sin(phase * 5 * math.pi - offset)

    def supports(self):
        return QPointF(24, 8), QPointF(self.width() - 24, 8)

    def rope_y(self, x):
        left, right = self.supports()
        t = max(0.0, min(1.0, (x - left.x()) / max(1, right.x() - left.x())))
        sag = (40 + 2.5 * self.breeze_motion(t)) * 4 * t * (1 - t)
        if not self._rope_offset:
            return left.y() + sag
        anchor = self._rope_anchor
        anchor_sag = (40 + 2.5 * self.breeze_motion(anchor)) * 4 * anchor * (1 - anchor)
        weight = self.rope_weight(t)
        blend = self.smoothstep(abs(self._rope_offset) / 25)
        return left.y() + sag + self._rope_offset * weight + blend * (anchor_sag * weight - sag)

    def rope_weight(self, t):
        distance = max(0.0, min(t / self._rope_anchor, (1 - t) / (1 - self._rope_anchor)))
        return math.sin(distance * math.pi / 2)

    def move_rope_anchor(self, x):
        left, right = self.supports()
        anchor = max(.02, min(.98, (x - left.x()) / (right.x() - left.x())))
        anchor_x = left.x() + anchor * (right.x() - left.x())
        rest_y = left.y() + (40 + 2.5 * self.breeze_motion(anchor)) * 4 * anchor * (1 - anchor)
        if abs(anchor - self._rope_anchor) > .000001:
            current_y = self.rope_y(anchor_x)
            self._rope_velocity *= self.rope_weight(anchor)
            self._rope_anchor = anchor
            self._rope_offset = current_y - rest_y
        return rest_y

    def hit_rope(self, point):
        left, right = self.supports()
        if not left.x() + 12 < point.x() < right.x() - 12:
            return False
        stroke = QPainterPathStroker()
        stroke.setWidth(12)
        return stroke.createStroke(self.rope_path()).contains(point)

    def animate_rope(self):
        self.step_rope(min(.05, self.rope_clock.restart() / 1000))

    def step_rope(self, elapsed):
        # Small integration steps keep the spring stable when rendering slows down.
        steps = max(1, math.ceil(elapsed * 120))
        dt = elapsed / steps
        stiffness, damping = (400, 28) if self._rope_dragging else (100, 5.8)
        target = self._rope_target if self._rope_dragging else 0.0
        if self._pin_tethered:
            if self._rope_offset == self._rope_target and self._rope_velocity == 0:
                return
            self._rope_offset = self._rope_target
            self._rope_velocity = 0.0
        else:
            for _ in range(steps):
                acceleration = stiffness * (target - self._rope_offset) - damping * self._rope_velocity
                self._rope_velocity += acceleration * dt
                self._rope_offset += self._rope_velocity * dt
        if not self._rope_dragging and not self._pin_tethered and abs(self._rope_offset) < .04 and abs(self._rope_velocity) < .1:
            self._rope_offset = self._rope_velocity = 0.0
            self.rope_timer.stop()
            if not self._dragging:
                self.resize(self.width(), 200)
        self.ensure_motion_space()
        self.rebuild_mask()
        self.update()

    def rope_path(self):
        key = (self.width(), self.breeze_phase, self._rope_anchor, self._rope_offset)
        if self._rope_path_key == key:
            return self._rope_path_cache
        path = QPainterPath()
        left, right = self.supports()
        path.moveTo(left)
        anchor_x = left.x() + self._rope_anchor * (right.x() - left.x())
        # Keep samples dense on the short side of a pull near a support.
        for start, end in ((left.x(), anchor_x), (anchor_x, right.x())):
            count = max(32, math.ceil((end - start) / 16))
            for index in range(1, count + 1):
                x = start + (end - start) * index / count
                path.lineTo(x, self.rope_y(x))
        path.lineTo(right)
        self._rope_path_key = key
        self._rope_path_cache = path
        return path

    def cards(self):
        cards = []
        centers = self.layout_centers()
        for pin in self.pins:
            center_x = centers[pin]
            rope_y = self.rope_y(center_x)
            index = self.style_indices[pin]
            angle = (-3, 2, -1.5, 3, -2)[index % 5] + self.swing * (1 if index % 2 else -1)
            angle += 1.7 * self.breeze_motion(index * .4)
            left, right = self.supports()
            weight = self.rope_weight((center_x - left.x()) / max(1, right.x() - left.x()))
            angle += max(-8, min(8, self._rope_velocity * .025)) * weight
            if self._dragging and pin is self._pressed_pin and self._pin_detached:
                rope_y = self._detached_anchor_y + self._drag_drop - self.DELETE_DISTANCE
            transform = QTransform()
            transform.translate(center_x, rope_y)
            transform.rotate(angle)
            transform.translate(-self.CLIP_ANCHOR.x(), -self.CLIP_ANCHOR.y())
            rect = QRectF(-self.CARD_WIDTH / 2, 0, self.CARD_WIDTH, self.CARD_HEIGHT)
            cards.append((pin, transform, rect, center_x, rope_y))
        front = self._pressed_pin if self._dragging else self.hovered or self._front_pin
        if front is not None:
            cards.sort(key=lambda card: card[0] is front)
        yield from cards

    def placement_bounds(self):
        margin = min(self.width() / 2, self.CARD_WIDTH / 2 + 28)
        return margin, self.width() - margin

    def center_slots(self):
        center = self.width() / 2
        count = len(self.pins)
        spacing = self.spacing
        slots = [center + (index - (count - 1) / 2) * spacing for index in range(count)]
        return slots

    def layout_centers(self):
        left, right = self.placement_bounds()
        preferred = dict(zip(self.pins, self.center_slots()))
        if not self.manual_positions:
            return preferred
        spacing = self.spacing
        for pin in self.manual_positions:
            preferred[pin] = left + self.positions[pin] * (right - left)
        ordered = sorted(self.pins, key=preferred.get)
        centers = {}
        previous = left - spacing
        for index, pin in enumerate(ordered):
            desired = preferred[pin]
            upper = right - (len(ordered) - 1 - index) * spacing
            center = max(previous + spacing, min(upper, max(left, desired)))
            centers[pin] = center
            previous = center
        return centers

    def card_viewport(self):
        return QRectF(0, 0, self.width(), self.height())

    def ensure_motion_space(self):
        if not (self._dragging or self._rope_dragging or self.rope_timer.isActive()):
            return
        bottom = max((transform.mapRect(rect.adjusted(-10, -28, 10, 24)).bottom()
                      for _, transform, rect, _, _ in self.cards()), default=200)
        height = min(self.target_screen.availableGeometry().height(), max(200, math.ceil(bottom / 200) * 200))
        if height > self.height():
            self.resize(self.width(), height)

    def rebuild_mask(self):
        if self.pins and self._dragging and self._pressed_pin is not None:
            _, image, bounds = self.drag_hint_artwork()
            self.drag_hint.present(image, bounds)
        elif self.drag_hint.isVisible():
            self.drag_hint.hide()
        if self._pixel_hit_testing:
            return
        region = self.input_region()
        if region != self.mask():
            self.setMask(region)

    def input_region(self):
        region = QRegion()
        if self.pins:
            stroke = QPainterPathStroker()
            stroke.setWidth(12)
            region |= QRegion(stroke.createStroke(self.rope_path()).toFillPolygon().toPolygon())
            for support in self.supports():
                region |= QRegion(QRectF(support.x() - 12, 0, 24, 16).toAlignedRect())
            for _, transform, rect, cx, y in self.cards():
                # Include the soft shadow and the clip, but let empty desktop areas pass through.
                card_region = QRegion(transform.mapRect(rect.adjusted(-10, -4, 10, 15)).toAlignedRect())
                card_region |= QRegion(QRectF(cx - 18, y - 16, 36, 54).toAlignedRect())
                region |= card_region & QRegion(self.card_viewport().toAlignedRect())
            if self.hide_button.isVisible():
                region |= QRegion(self.hide_button.geometry(), QRegion.RegionType.Ellipse)
        return region

    def animate(self, value):
        self.swing = float(value)
        self.rebuild_mask()
        self.update()

    def schedule_breeze(self):
        if self.isVisible() and self.pins:
            self.breeze_timer.start(random.randint(8000, 18000))

    def start_breeze(self):
        if self.isVisible() and self.pins:
            self.breeze_animation.start()

    def animate_breeze(self, value):
        self.breeze_phase = float(value)
        # These two components bound the change at every clip, regardless of phase offset.
        wind = (self.breeze_motion(), self.breeze_motion(math.pi / 2))
        # Rope travel plus card rotation moves the far corner by at most ~7 px per unit.
        # Accumulate subpixel motion, always rendering the exact final resting pose.
        if 0 < value < 1 and math.dist(wind, self._painted_wind) < .035:
            return
        self._painted_wind = wind
        self.rebuild_mask()
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self.rebuild_mask()
        self.update()
        self.schedule_breeze()

    def show_hide_control(self):
        if self.pins and not self._dragging and not self._rope_dragging:
            self.control_timer.stop()
            self.hide_button.show()
            self.hide_button.raise_()
            self.rebuild_mask()

    def hide_control_if_outside(self):
        if not self.underMouse() and not self.hide_button.underMouse():
            self.hide_button.hide()
            self.rebuild_mask()

    def enterEvent(self, event):
        self.show_hide_control()
        super().enterEvent(event)

    def hideEvent(self, event):
        self.control_timer.stop()
        self.hide_button.hide()
        self.notice.hide()
        self.drag_hint.hide()
        self.notice_timer.stop()
        self.cancel_drag()
        self._rope_dragging = False
        self.rope_timer.stop()
        self._rope_offset = self._rope_velocity = self._rope_target = 0.0
        self.resize(self.width(), 200)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.breeze_timer.stop()
        self.breeze_animation.stop()
        self.breeze_phase = 0.0
        self._painted_wind = (0.0, 0.0)
        self.animation.stop()
        self.swing = 0.0
        super().hideEvent(event)

    def show_notice(self, text):
        self.notice.setText(text)
        self.notice.adjustSize()
        area = self.target_screen.availableGeometry()
        self.notice.move(area.center().x() - self.notice.width() // 2, area.top() + 205)
        self.notice.show()
        self.notice_timer.start(3000)

    def add_pin(self, pin):
        self.positions[pin] = .5
        self.style_indices[pin] = self._next_style_index
        self._next_style_index += 1
        self.pins.append(pin)
        pin.image_changed.connect(self.refresh_thumbnail)
        self.rebuild_mask()
        self.animation.stop()
        self.animation.start()
        self.show()

    def refresh_thumbnail(self):
        if not self.isVisible():
            return
        changed = self.sender()
        for pin, transform, rect, _, _ in self.cards():
            if pin is changed:
                self.update(transform.mapRect(rect).toAlignedRect())
                return

    def remove_pin(self, pin):
        if pin in self.pins:
            self.pins.remove(pin)
        self.positions.pop(pin, None)
        self.manual_positions.discard(pin)
        self.style_indices.pop(pin, None)
        if self._front_pin is pin:
            self._front_pin = None
        if self.hovered is pin:
            self.hovered = None
        self.rebuild_mask()
        self.update()
        if not self.pins:
            self.hide()

    def draw_handle(self, painter):
        handle = QPainterPath()
        handle.moveTo(-6, 2)
        handle.lineTo(-8, -14)
        handle.cubicTo(-10, -25, 10, -25, 8, -14)
        handle.lineTo(6, 2)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#667b89"), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawPath(handle)
        painter.setPen(QPen(QColor("#e8f0f4"), 1.3))
        painter.drawPath(handle)

    def decoration(self, index, rect):
        ratio = self.devicePixelRatioF()
        if self._artwork_ratio != ratio:
            self._artwork.clear()
            self._artwork_ratio = ratio
        if index in self._artwork:
            return self._artwork[index]
        frame = index == "frame"
        width, height = (self.CARD_WIDTH + 16, self.CARD_HEIGHT + 24) if frame else (32, 46)
        image = QPixmap(math.ceil(width * ratio), math.ceil(height * ratio))
        image.setDevicePixelRatio(ratio)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if frame:
            painter.translate(width / 2, 8)
            painter.setPen(Qt.PenStyle.NoPen)
            for spread, alpha in [(7, 9), (4, 17), (1, 26)]:
                painter.setBrush(QColor(0, 0, 0, alpha))
                painter.drawRoundedRect(rect.adjusted(-spread, 4 - spread, spread, 5 + spread), 20, 20)
            painter.setBrush(QColor("#f8f7f2"))
            painter.drawRoundedRect(rect, 18, 18)
        else:
            painter.translate(16, 26)
            self.draw_handle(painter)
            color = QColor(("#ef7793", "#6ca5eb", "#f1b653", "#72bf9e", "#aa8cdd")[index])
            body = QPainterPath()
            body.moveTo(-12, -1)
            body.lineTo(12, -1)
            body.lineTo(9, 13)
            body.lineTo(-9, 13)
            body.closeSubpath()
            gradient = QLinearGradient(0, -1, 0, 13)
            gradient.setColorAt(0, color.lighter(125))
            gradient.setColorAt(1, color.darker(112))
            painter.setBrush(gradient)
            painter.setPen(QPen(color.darker(130), .8))
            painter.drawPath(body)
            painter.setBrush(color.darker(110))
            painter.drawRoundedRect(QRectF(-12, -3, 24, 4), 1.5, 1.5)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#e6edf0"), 1.4))
            painter.drawRoundedRect(QRectF(-5, 3, 10, 13), 3, 3)
        painter.end()
        self._artwork[index] = image
        return image

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        # Visible mounts attach the rope to the screen's top edge.
        for support in self.supports():
            plate = QRectF(support.x() - 11, 0, 22, 14)
            gradient = QLinearGradient(plate.topLeft(), plate.bottomLeft())
            gradient.setColorAt(0, QColor("#d3dce0"))
            gradient.setColorAt(1, QColor("#738894"))
            painter.setBrush(gradient)
            painter.setPen(QPen(QColor("#536976"), 1))
            painter.drawRoundedRect(plate, 3, 3)
            painter.setBrush(QColor("#5b717d"))
            painter.drawEllipse(QPointF(support.x(), 5), 3, 3)
            painter.setPen(QPen(QColor("#dfe7eb"), 1))
            painter.drawLine(QPointF(support.x() - 2, 5), QPointF(support.x() + 2, 5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if self._pixel_hit_testing:
            painter.setPen(QPen(QColor(0, 0, 0, 1), 12, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawPath(self.rope_path())
        painter.setPen(QPen(QColor(0, 0, 0, 50), 3))
        painter.drawPath(self.rope_path().translated(0, 1))
        painter.setPen(QPen(QColor("#b5ae9e"), 1.5))
        painter.drawPath(self.rope_path())
        painter.save()
        painter.setClipRect(self.card_viewport())
        dirty = QRectF(event.rect())
        cards = [(pin, transform, rect) for pin, transform, rect, _, _ in self.cards()
                 if transform.mapRect(rect.adjusted(-16, -28, 16, 20)).intersects(dirty)]
        for pin, transform, rect in cards:
            painter.save()
            painter.setTransform(transform)
            painter.drawPixmap(-self.CARD_WIDTH // 2 - 8, -8, self.decoration("frame", rect))
            clip = QPainterPath()
            clip.addRoundedRect(rect.adjusted(3, 3, -3, -3), 15, 15)
            painter.setClipPath(clip, Qt.ClipOperation.IntersectClip)
            image = pin.thumbnail((rect.size() * self.devicePixelRatioF()).toSize())
            fitted = image.size().scaled(rect.size().toSize(), Qt.AspectRatioMode.KeepAspectRatio)
            image_rect = QRectF(0, 0, fitted.width(), fitted.height())
            image_rect.moveCenter(rect.center())
            painter.drawPixmap(image_rect, image, QRectF(image.rect()))
            painter.restore()
            painter.save()
            painter.setTransform(transform)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#96f0cf") if pin is self.hovered else QColor(255, 255, 255, 180), 2))
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 17, 17)
            painter.restore()
        # Draw every clip above all overlapping pictures so each handle stays visible.
        for pin, transform, rect in cards:
            painter.save()
            painter.setTransform(transform)
            index = self.style_indices[pin] % 5
            painter.drawPixmap(-16, -26, self.decoration(index, rect))
            if pin is self.hovered and not self._dragging:
                button = self.delete_button_rect(rect)
                painter.setBrush(QColor("#db5a68"))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(button)
                painter.setPen(QPen(QColor("#ffffff"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                center = button.center()
                painter.drawLine(center + QPointF(-3, -3), center + QPointF(3, 3))
                painter.drawLine(center + QPointF(3, -3), center + QPointF(-3, 3))
            painter.restore()
        painter.restore()

    def hit_pin(self, point):
        if not self.card_viewport().contains(point):
            return None
        if self.hovered is not None and not self._dragging and self.hit_delete(self.hovered, point):
            return self.hovered
        cards = list(self.cards())
        for pin, transform, _, _, _ in reversed(cards):
            inverse, valid = transform.inverted()
            if valid and QRectF(-18, -25, 36, 44).contains(inverse.map(point)):
                return pin
        for pin, transform, rect, _, _ in reversed(cards):
            inverse, valid = transform.inverted()
            if valid and rect.contains(inverse.map(point)):
                return pin
        return None

    def mouseMoveEvent(self, event):
        if self._rope_dragging:
            rest_y = self.move_rope_anchor(event.position().x())
            self._rope_target = max(-20, min(110, event.position().y() - self._rope_pointer_gap - rest_y))
            self.rebuild_mask()
            self.update()
            return
        if self._pressed_pin is not None and event.buttons() & Qt.MouseButton.LeftButton:
            if self._press_delete:
                return
            delta = event.position() - self._press_pos
            if not self._dragging and delta.manhattanLength() >= QApplication.startDragDistance():
                self._dragging = True
                self._pin_tethered = True
                self.rope_clock.start()
                self.rope_timer.start()
            if self._dragging:
                left, right = self.placement_bounds()
                center_x = max(left, min(right, event.position().x() - self._drag_offset_x))
                self.positions[self._pressed_pin] = (center_x - left) / max(1, right - left)
                self.manual_positions.add(self._pressed_pin)
                self._drag_drop = max(0.0, event.position().y() - self._press_pos.y())
                if self._pin_tethered:
                    center_x = self.layout_centers()[self._pressed_pin]
                    rest_y = self.move_rope_anchor(center_x)
                    lateral_pull = min(18, abs(delta.x()) * .12)
                    desired_y = self._drag_anchor_y + min(self._drag_drop, self.DELETE_DISTANCE) + lateral_pull
                    self._rope_target = max(-20, min(110, desired_y - rest_y))
                    self._rope_offset = self._rope_target
                    self._rope_velocity = 0.0
                    if self._drag_drop >= self.DELETE_DISTANCE:
                        self._detached_anchor_y = self.rope_y(center_x)
                        self._pin_tethered = False
                        self._pin_detached = True
                        self._rope_target = 0.0
                self.ensure_motion_space()
                self.rebuild_mask()
                self.update()
            return
        self.show_hide_control()
        hovered = self.hit_pin(event.position())
        if hovered is not self.hovered:
            self.hovered = hovered
            self.setToolTip("点击看大图 · 左右拖动放置 · 下拉删除" if hovered else "")
            self.rebuild_mask()
            self.update()
        if hovered is None:
            on_rope = self.hit_rope(event.position())
            self.setCursor(Qt.CursorShape.OpenHandCursor if on_rope else Qt.CursorShape.PointingHandCursor)
            self.setToolTip("按住拉动绳索，松手回弹" if on_rope else "")
        else:
            self.setCursor(Qt.CursorShape.PointingHandCursor)

    def leaveEvent(self, event):
        if self._pressed_pin is not None or self._rope_dragging:
            return
        self.hovered = None
        self.control_timer.start(600)
        self.rebuild_mask()
        self.update()

    @staticmethod
    def delete_button_rect(rect):
        return QRectF(rect.right() - 28, rect.top() + 8, 20, 20)

    def hit_delete(self, pin, point):
        for candidate, transform, rect, _, _ in self.cards():
            if candidate is pin:
                inverse, valid = transform.inverted()
                return valid and self.delete_button_rect(rect).contains(inverse.map(point))
        return False

    def drag_hint_text(self):
        return "松开鼠标后确认删除" if self._drag_drop >= self.DELETE_DISTANCE else "向下继续拖动后删除，或左右移动位置"

    def drag_hint_path(self):
        return self.drag_hint_artwork()[0]

    def drag_hint_artwork(self):
        text = self.drag_hint_text()
        ratio = self.devicePixelRatioF()
        key = (text, self.width(), self.font().key(), ratio)
        if key in self._hint_cache:
            return self._hint_cache[key]
        font = QFont(self.font())
        font.setPixelSize(16)
        font.setBold(True)
        width = QFontMetricsF(font).horizontalAdvance(text)
        path = QPainterPath()
        path.addText(QPointF(max(8, (self.width() - width) / 2), 30), font, text)
        bounds = path.boundingRect().adjusted(-5, -5, 5, 5).toAlignedRect()
        image = QPixmap(math.ceil(bounds.width() * ratio), math.ceil(bounds.height() * ratio))
        image.setDevicePixelRatio(ratio)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(-bounds.topLeft())
        painter.setPen(QPen(QColor(0, 0, 0, 190), 3, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(QColor(0, 0, 0, 190))
        painter.drawPath(path.translated(.5, .5))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#ffffff"))
        painter.drawPath(path)
        painter.end()
        self._hint_cache[key] = (path, image, bounds)
        return self._hint_cache[key]

    def restore_drag_position(self):
        if self._pressed_pin is not None:
            if not self._original_manual:
                self.manual_positions.discard(self._pressed_pin)
            if self._original_position is None:
                self.positions.pop(self._pressed_pin, None)
            else:
                self.positions[self._pressed_pin] = self._original_position

    def cancel_drag(self):
        self.restore_drag_position()
        if self._pin_tethered:
            self._rope_target = 0.0
        self._pin_tethered = False
        self._pin_detached = False
        self._pressed_pin = None
        self._dragging = False
        self._drag_drop = 0.0
        if self.height() != 200 and not self.rope_timer.isActive():
            self.resize(self.width(), 200)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            pin = self.hit_pin(event.position())
            if pin is not None:
                self.control_timer.stop()
                self.hide_button.hide()
                self._pressed_pin = pin
                self._front_pin = pin
                self.hovered = pin
                self._press_pos = event.position()
                self._original_position = self.positions.get(pin)
                self._original_manual = pin in self.manual_positions
                self._press_delete = self.hit_delete(pin, event.position())
                card = next(card for card in self.cards() if card[0] is pin)
                self._drag_anchor_y = card[4]
                self._pin_detached = False
                self._drag_offset_x = event.position().x() - card[3]
                self.update()
            elif self.hit_rope(event.position()):
                self._rope_pointer_gap = event.position().y() - self.rope_y(event.position().x())
                self.move_rope_anchor(event.position().x())
                self._rope_target = self._rope_offset
                self._rope_dragging = True
                self.hovered = None
                self.control_timer.stop()
                self.hide_button.hide()
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                self.rope_clock.start()
                self.rope_timer.start()
                self.rebuild_mask()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._rope_dragging:
            self._rope_dragging = False
            self._rope_target = 0.0
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            return
        pin = self._pressed_pin
        if pin is not None:
            dragging = self._dragging
            delete = self._drag_drop >= self.DELETE_DISTANCE if dragging else self._press_delete and self.hit_delete(pin, event.position())
            button_press = self._press_delete
            if dragging and not delete:
                self._original_position = self.positions.get(pin)
                self._original_manual = True
            self.cancel_drag()
            self.rebuild_mask()
            self.update()
            if delete:
                pin.request_discard()
            elif not dragging and not button_press and self.hit_pin(event.position()) is pin:
                self.open_preview(pin)
            return

    def open_preview(self, pin):
        area = self.target_screen.availableGeometry()
        if not pin.isVisible():
            pin.set_scale(min(1, area.width() * .85 / pin.base_size.width(),
                              area.height() * .8 / pin.base_size.height()))
            pin.move(area.center() - QPoint(pin.width() // 2, pin.height() // 2))
            pin.setWindowOpacity(1)
        pin.show()
        pin.raise_()
        pin.activateWindow()
        pin.setFocus()

    def wheelEvent(self, event):
        event.ignore()

    def contextMenuEvent(self, event):
        pin = self.hit_pin(QPointF(event.pos()))
        if not pin:
            return
        menu = QMenu(self)
        menu.addAction("查看大图", lambda: self.open_preview(pin))
        menu.addAction("编辑标注…", pin.open_editor)
        menu.addAction("复制图片（含标注）", pin.copy_image)
        menu.addAction("另存为 PNG…", pin.save_image)
        menu.addSeparator()
        menu.addAction("删除此截图…", pin.request_discard)
        menu.exec(event.globalPos())
