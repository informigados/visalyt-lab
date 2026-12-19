from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSlider, QStyle, QStyleOptionSlider, QWidget

from .domain import Point
from .theme import COLORS

TOOLS = {"pan": 0, "point": 1, "distance": 2, "angle": 3, "area": 0, "region": 2,
         "ratio": 4, "calibration": 2, "note": 1, "correction": 1}


class TimelineSlider(QSlider):
    def __init__(self):
        super().__init__(Qt.Orientation.Horizontal)
        self.colors = COLORS["dark"]
        self.markers: set[int] = set()
        self.interval: tuple[int, int] | None = None
        self.setMinimumHeight(24)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.maximum() <= self.minimum():
            return
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        slider = QStyle.ComplexControl.CC_Slider
        groove = self.style().subControlRect(slider, option, QStyle.SubControl.SC_SliderGroove, self)
        handle = self.style().subControlRect(slider, option, QStyle.SubControl.SC_SliderHandle, self)
        start = groove.left() + handle.width() / 2
        span = max(0, groove.width() - handle.width())

        def position(timestamp):
            value = min(self.maximum(), max(self.minimum(), timestamp // 1000))
            return start + QStyle.sliderPositionFromValue(self.minimum(), self.maximum(), value, span,
                                                         option.upsideDown)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.interval:
            painter.setPen(QPen(QColor(self.colors["accent"]), 2))
            painter.drawLine(QPointF(position(self.interval[0]), self.height() - 3),
                             QPointF(position(self.interval[1]), self.height() - 3))
        painter.setPen(QPen(QColor(self.colors["warn"]), 2.4))
        used = set()
        for timestamp in self.markers:
            x = position(timestamp)
            if x not in used:
                painter.drawPoint(QPointF(x, self.height() - 3))
                used.add(x)


def shape(painter: QPainter, kind: str, points: list[QPointF], complete=True):
    if not points:
        return
    if kind == "region" and len(points) == 2:
        painter.drawRect(QRectF(*points).normalized())
    elif kind == "ratio":
        for a, b in zip(points[::2], points[1::2]):
            painter.drawLine(a, b)
    else:
        path = QPainterPath(points[0])
        for point in points[1:]:
            path.lineTo(point)
        if kind == "area" and complete and len(points) >= 3:
            path.closeSubpath()
        painter.drawPath(path)
    for point in points:
        painter.drawEllipse(point, 3.5, 3.5)


def paint_records(painter, screen_points, records):
    for record in records:
        points = screen_points(record["points"])
        painter.setPen(QPen(QColor("#081524"), 4.5))
        shape(painter, record["kind"], points)
        color = "#ffcf6b" if record["kind"] in {"calibration", "note"} else "#42f6cb"
        painter.setPen(QPen(QColor(color), 2))
        shape(painter, record["kind"], points)


def annotated_frame(image, records, sample, trajectory, correction, region, max_edge=None):
    preview = image
    if max_edge and max(image.width(), image.height()) > max_edge:
        preview = image.scaled(max_edge, max_edge, Qt.AspectRatioMode.KeepAspectRatio,
                               Qt.TransformationMode.SmoothTransformation)
    result = preview.convertToFormat(QImage.Format.Format_RGB32).copy()
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    scale_x, scale_y = result.width() / image.width(), result.height() / image.height()

    def identity(points):
        return [QPointF(x * scale_x, y * scale_y) for x, y in points]

    Canvas.paint_motion(painter, identity, sample, trajectory, correction, region)
    paint_records(painter, identity, records)
    painter.end()
    return result


class Canvas(QWidget):
    geometry_added = Signal(str, object)
    zoom_changed = Signal(float)
    playback_requested = Signal()
    step_requested = Signal(int)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(320, 220)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(self.tr("Media viewport"))
        self.colors = COLORS["dark"]
        self.image = QImage()
        self.zoom = 1.0
        self.offset = QPointF()
        self.drag = None
        self.tool = "pan"
        self.pending: list[Point] = []
        self.keyboard_point: Point | None = None
        self.overlays: list[dict] = []
        self.show_overlays = True
        self.editable = True
        self.motion_sample = None
        self.trajectory = []
        self.correction = None
        self.motion_region = None
        self.setCursor(QCursor(Qt.CursorShape.OpenHandCursor))

    def set_image(self, image: QImage | None, reset: bool = False):
        self.image = image if image is not None else QImage()
        self.pending.clear()
        self.keyboard_point = None
        if reset:
            self.fit()
        self.update()

    def set_tool(self, tool: str):
        self.tool = tool
        self.pending.clear()
        self.keyboard_point = None
        self.setCursor(QCursor(Qt.CursorShape.OpenHandCursor if tool == "pan" else Qt.CursorShape.CrossCursor))
        self.update()

    def fit(self):
        self.zoom = 1
        self.offset = QPointF()
        self.zoom_changed.emit(1)
        self.update()

    def zoom_by(self, factor: float, anchor: QPointF | None = None):
        if self.image.isNull():
            return
        old_zoom = self.zoom
        self.zoom = min(12.0, max(0.25, self.zoom * factor))
        if anchor is not None:
            center = QPointF(self.width() / 2, self.height() / 2)
            self.offset += (center + self.offset - anchor) * (self.zoom / old_zoom - 1)
        self.zoom_changed.emit(self.zoom)
        self.update()

    def image_rect(self) -> QRectF:
        scale = min(self.width() / self.image.width(), self.height() / self.image.height()) * self.zoom
        width, height = scale * self.image.width(), scale * self.image.height()
        return QRectF((self.width() - width) / 2 + self.offset.x(),
                      (self.height() - height) / 2 + self.offset.y(), width, height)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(self.colors["canvas"]))
        if self.image.isNull():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(self.colors["grid"]))
            for y in range(16, self.height(), 24):
                for x in range(16, self.width(), 24):
                    painter.drawEllipse(QPointF(x, y), 1.2, 1.2)
            return
        target = self.image_rect()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(target, self.image)
        painter.setClipRect(target)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        def screen_points(points):
            return [target.topLeft() + QPointF(x * target.width() / self.image.width(),
                                               y * target.height() / self.image.height()) for x, y in points]

        if self.show_overlays:
            self.paint_motion(painter, screen_points, self.motion_sample, self.trajectory, self.correction,
                              self.motion_region)
            paint_records(painter, screen_points, self.overlays)
        painter.setPen(QPen(QColor("#ffcf6b"), 2))
        shape(painter, self.tool, screen_points(self.pending), complete=False)
        if self.keyboard_point is not None and self.hasFocus():
            point = screen_points([self.keyboard_point])[0]
            painter.drawLine(point - QPointF(8, 0), point + QPointF(8, 0))
            painter.drawLine(point - QPointF(0, 8), point + QPointF(0, 8))

    @staticmethod
    def paint_motion(painter, screen_points, sample, trajectory, correction, region):
        path = QPainterPath()
        drawing = False
        for point in trajectory:
            if point is None:
                drawing = False
                continue
            position = screen_points([point])[0]
            if drawing:
                path.lineTo(position)
            else:
                path.moveTo(position)
            drawing = True
        painter.setPen(QPen(QColor("#071521"), 4.5))
        painter.drawPath(path)
        painter.setPen(QPen(QColor("#42f6cb"), 2.2))
        painter.drawPath(path)
        sample = sample or {}
        if sample.get("point"):
            painter.setBrush(QColor("#071521"))
            painter.drawEllipse(screen_points([sample["point"]])[0], 5.0, 5.0)
            painter.setBrush(Qt.BrushStyle.NoBrush)
        if correction:
            point = screen_points([correction["point"]])[0]
            painter.setPen(QPen(QColor("#ffcf6b"), 2.5))
            painter.drawEllipse(point, 6, 6)
        if not sample.get("grid"):
            return
        painter.save()
        if region and len(region) > 2:
            points = screen_points(region)
            clip = QPainterPath(points[0])
            for point in points[1:]:
                clip.lineTo(point)
            clip.closeSubpath()
            painter.setClipPath(clip, Qt.ClipOperation.IntersectClip)
        reference = max(sample["value"] * 3, 1)
        for x, y, w, h, dx, dy in sample["grid"]:
            a, b = screen_points([(x, y), (x + w, y + h)])
            strength = min(1, (dx * dx + dy * dy) ** 0.5 / reference)
            hue = (0.47 - 0.39 * strength)
            painter.fillRect(QRectF(a, b), QColor.fromHsvF(hue, 0.75, 0.97, 0.12 + strength * 0.30))
            cx, cy = x + w / 2, y + h / 2
            start, end = screen_points([(cx, cy), (cx + dx, cy + dy)])
            painter.setPen(QPen(QColor("#071521"), 2.4))
            painter.drawLine(start, end)
            painter.setPen(QPen(QColor("#e1fff7"), 1))
            painter.drawLine(start, end)
        painter.restore()

    def mark(self, point: Point):
        if self.tool == "area":
            if len(self.pending) < 32:
                self.pending.append(point)
            self.update()
            return
        self.pending.append(point)
        if len(self.pending) == TOOLS[self.tool]:
            self.geometry_added.emit(self.tool, tuple(self.pending))
            self.pending.clear()
        self.update()

    def complete_polygon(self):
        if len(self.pending) >= 3:
            points = tuple(self.pending)
            self.pending.clear()
            self.geometry_added.emit("area", points)
            self.update()

    def mousePressEvent(self, event):
        if not self.editable and self.tool != "pan":
            return
        if self.tool == "area" and event.button() == Qt.MouseButton.RightButton:
            self.complete_polygon()
            return
        if self.image.isNull() or event.button() != Qt.MouseButton.LeftButton:
            return
        self.keyboard_point = None
        position = event.position()
        if self.tool == "pan":
            self.drag = position
            self.setCursor(QCursor(Qt.CursorShape.ClosedHandCursor))
            return
        target = self.image_rect()
        if target.contains(position):
            x = (position.x() - target.x()) * self.image.width() / target.width()
            y = (position.y() - target.y()) * self.image.height() / target.height()
            self.mark((min(x, self.image.width() - 1), min(y, self.image.height() - 1)))

    def mouseMoveEvent(self, event):
        if self.drag is not None:
            self.offset += event.position() - self.drag
            self.drag = event.position()
            self.update()

    def mouseReleaseEvent(self, event):
        if self.drag is not None:
            self.drag = None
            self.setCursor(QCursor(Qt.CursorShape.OpenHandCursor))

    def wheelEvent(self, event):
        if not self.image.isNull():
            self.zoom_by(1.2 ** (event.angleDelta().y() / 120), event.position())
            event.accept()

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.pending.clear()
            self.update()
        elif self.image.isNull():
            super().keyPressEvent(event)
            return
        elif key == Qt.Key.Key_Space:
            self.playback_requested.emit()
        elif self.tool == "pan" and key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            self.step_requested.emit(-1 if key == Qt.Key.Key_Left else 1)
        elif self.tool != "pan" and self.editable:
            movement = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0),
                        Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}
            point = self.keyboard_point or (self.image.width() // 2, self.image.height() // 2)
            if key in movement:
                step = 10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
                dx, dy = movement[key]
                self.keyboard_point = (min(max(0, point[0] + dx * step), self.image.width() - 1),
                                       min(max(0, point[1] + dy * step), self.image.height() - 1))
                target = self.image_rect()
                x = target.left() + self.keyboard_point[0] * target.width() / self.image.width()
                y = target.top() + self.keyboard_point[1] * target.height() / self.image.height()
                self.offset += QPointF(min(max(x, 12), self.width() - 12) - x,
                                       min(max(y, 12), self.height() - 12) - y)
                self.update()
            elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if self.tool == "area" and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                    self.complete_polygon()
                else:
                    self.keyboard_point = point
                    self.mark(point)
            else:
                super().keyPressEvent(event)
                return
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def focusOutEvent(self, event):
        self.update()
        super().focusOutEvent(event)
