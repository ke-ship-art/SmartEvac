"""Draw and navigate exit events on the replay time axis."""

from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QMenu, QSlider, QToolTip, QWidget


@dataclass(frozen=True)
class ReplayEvent:
    event_id: str
    exit_id: str
    label: str
    time_s: float
    jump_s: float
    reopens: bool
    before_s: float | None = None
    after_s: float | None = None
    changes_state: bool = False

    @property
    def color(self):
        return QColor('#077c69' if self.reopens else '#ae3038')


def show_event_menu(widget, events, global_position, request_event):
    menu=QMenu(widget)
    for event in events:
        if event.before_s is not None:
            menu.addAction(f'{event.label} · 事件前',lambda key=event.event_id:request_event(key,False))
        suffix='事件后' if event.after_s is not None else '计划时刻'
        menu.addAction(f'{event.label} · {suffix}',lambda key=event.event_id:request_event(key,True))
    menu.exec(global_position)


def _hover_halo_style(color, width):
    fill = QColor(color)
    fill.setAlpha(48)
    ring = QColor(color)
    ring.setAlpha(150)
    return QPen(ring, width), fill


class ReplayTimeline(QSlider):
    event_requested = Signal(int, bool)
    INSET = 9
    MARKER_Y = 8
    TRACK_Y = 21

    def __init__(self):
        super().__init__(Qt.Orientation.Horizontal)
        self.events = ()
        self._hovered_index = None
        self.setFixedHeight(30)
        self.setTracking(False)
        self.setMouseTracking(True)
        self.setAccessibleName('回放时间轴（秒）')
        self.setToolTip('拖动回看。点击标记跳到事件后，右键可选择事件前后。')
        self.sliderMoved.connect(self.update)
        self.valueChanged.connect(self.update)

    def set_events(self, events):
        if self.events != events:
            self.events = events
            self._hovered_index = None
            self.update()

    def position_x(self, centiseconds):
        span = max(1, self.width() - 2 * self.INSET)
        return self.INSET + span * centiseconds / max(1, self.maximum())

    def event_position(self, index):
        return QPointF(self.position_x(100 * self.events[index].time_s), self.MARKER_Y).toPoint()

    def events_at(self, point):
        if point.y() > self.MARKER_Y + 9:
            return []
        return [i for i in range(len(self.events)) if abs(self.event_position(i).x() - point.x()) <= 10]

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        x1, x2 = self.INSET, self.width() - self.INSET
        head = self.position_x(self.sliderPosition())
        y = self.TRACK_Y
        stroke = QPen(QColor('#c3d1e2'), 4)
        stroke.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(stroke)
        painter.drawLine(QPointF(x1, y), QPointF(x2, y))
        stroke.setColor(QColor('#2459b6'))
        painter.setPen(stroke)
        if self.isEnabled():
            painter.drawLine(QPointF(x1, y), QPointF(head, y))
        for index, point in enumerate(self.events):
            x = self.event_position(index).x()
            if index == self._hovered_index and self.isEnabled():
                pen, brush = _hover_halo_style(point.color, 1.5)
                painter.setPen(pen)
                painter.setBrush(brush)
                painter.drawEllipse(QPointF(x, self.MARKER_Y), 7.5, 7.5)
            painter.setPen(QPen(point.color, 1))
            painter.drawLine(QPointF(x, self.MARKER_Y), QPointF(x, y - 3))
            painter.setBrush(point.color if point.after_s is not None else QColor('white'))
            painter.drawPolygon(QPolygonF([
                QPointF(x, self.MARKER_Y - 5), QPointF(x + 5, self.MARKER_Y),
                QPointF(x, self.MARKER_Y + 5), QPointF(x - 5, self.MARKER_Y),
            ]))
        painter.setPen(QPen(QColor('#2459b6' if self.isEnabled() else '#94a3b8'), 2))
        painter.setBrush(QColor('white'))
        painter.drawEllipse(QPointF(head, y), 6, 6)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor('#2459b6'), 1, Qt.PenStyle.DotLine))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 3, 3)

    def event_menu(self, indices, global_position):
        show_event_menu(self, (self.events[i] for i in indices), global_position, self.request_event)

    def request_event(self, event_id, after):
        for index, event in enumerate(self.events):
            if event.event_id == event_id:
                self.event_requested.emit(index, after)
                return

    def contextMenuEvent(self, event):
        indices = (range(len(self.events)) if event.reason() == event.Reason.Keyboard else self.events_at(event.pos()))
        if indices and self.isEnabled():
            self.event_menu(indices, event.globalPos())
            event.accept()
        else:
            super().contextMenuEvent(event)

    def move_playhead(self, x):
        span = max(1, self.width() - 2 * self.INSET)
        self.setSliderPosition(round((x - self.INSET) * self.maximum() / span))

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        indices = self.events_at(event.position())
        if len(indices) == 1:
            self.event_requested.emit(indices[0], True)
        elif indices:
            self.event_menu(indices, event.globalPosition().toPoint())
        else:
            self.setSliderDown(True)
            self.move_playhead(event.position().x())
        event.accept()

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self.move_playhead(event.position().x())
            return
        if not self.isEnabled():
            if self._hovered_index is not None:
                self._hovered_index = None
                self.update()
            self.setCursor(Qt.CursorShape.ArrowCursor)
            QToolTip.hideText()
            return
        pos = event.position()
        indices = self.events_at(pos)
        hovered = indices[0] if indices else None
        if hovered != self._hovered_index:
            self._hovered_index = hovered
            self.update()
        over_slider = (self.INSET - 6 <= pos.x() <= self.width() - self.INSET + 6
                       and abs(pos.y() - self.TRACK_Y) <= 8)
        self.setCursor(Qt.CursorShape.PointingHandCursor if (indices or over_slider)
                       else Qt.CursorShape.ArrowCursor)
        if indices:
            labels = '\n'.join(self.events[i].label for i in indices)
            QToolTip.showText(event.globalPosition().toPoint(), labels + '\n右键选择事件前后', self)
        else:
            QToolTip.hideText()

    def leaveEvent(self, event):
        if self._hovered_index is not None:
            self._hovered_index = None
            self.update()
        self.unsetCursor()
        QToolTip.hideText()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.isSliderDown():
            self.move_playhead(event.position().x())
            self.setSliderDown(False)
        event.accept()
