from time import monotonic
from PySide6.QtCore import Qt, Signal, QRectF, QTimer, QPointF
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QGraphicsView, QGraphicsScene, QGraphicsItem
from .theme import density_color


class MapItem(QGraphicsItem):
    def __init__(self):
        super().__init__()
        self.scene_data = None
        self.snapshot = None
        self.heatmap = None
        self.show_heat = False
        self.render_positions = {}
        self.trails = {}

    def boundingRect(self):
        s = self.scene_data
        return QRectF(0, 0, s.width*20, s.height*20) if s else QRectF()

    def paint(self, painter, option, widget=None):
        s = self.scene_data
        if s is None:
            return
        painter.setPen(QPen(QColor('#dbe3ee'), .5))
        density = self.heatmap if self.heatmap is not None else (self.snapshot.density if self.snapshot else None)
        for y, row in enumerate(s.grid):
            for x, cell in enumerate(row):
                color = QColor({0:'#f5f8fc', 1:'#394b63', 2:'#18a889'}[cell])
                painter.setBrush(color)
                painter.drawRect(QRectF(x*20, y*20, 20, 20))
                if cell == 0 and self.show_heat and density and density[y][x] is not None:
                    painter.setBrush(density_color(density[y][x]))
                    painter.drawRect(QRectF(x*20, y*20, 20, 20))
        painter.setPen(Qt.PenStyle.NoPen)
        targets = dict(self.snapshot.target_exit_ids) if self.snapshot else {}
        palette = ['#2463eb', '#e28b20', '#8b5cf6', '#e44973']
        colors = {e.exit_id:palette[i % 4] for i,e in enumerate(s.exits)}
        people = self.snapshot.active_positions if self.snapshot else s.agents
        for a in people:
            color = QColor(colors.get(targets.get(a.agent_id), '#2463eb'))
            px, py = self.render_positions.get(a.agent_id, (a.x, a.y))
            trail = self.trails.get(a.agent_id)
            if trail:
                tx, ty = trail
                trail_color = QColor(color); trail_color.setAlpha(130)
                painter.setPen(QPen(trail_color, 2.5))
                painter.drawLine(QPointF(tx*20+10,ty*20+10), QPointF(px*20+10,py*20+10))
            painter.setPen(QPen(QColor('#ffffff'), 1.4))
            painter.setBrush(color)
            painter.drawEllipse(QRectF(px*20+3, py*20+3, 14, 14))
        painter.setPen(QColor('#087562'))
        for e in s.exits:
            x,y = e.cells[0]
            painter.drawText(QRectF(x*20, y*20, 65, 20), e.exit_id)


class MapView(QGraphicsView):
    edit = Signal(int, int)

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.map_item = MapItem()
        self.scene().addItem(self.map_item)
        self.editable = True
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setBackgroundBrush(QColor('#e9eef5'))
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.animation = QTimer(self)
        self.animation.setInterval(16)
        self.animation.timeout.connect(self._animate)
        self._received_at = monotonic()

    def _animate(self):
        ratio = min(1., (monotonic()-self._animation_start)/self._animation_duration)
        self.map_item.render_positions = {
            key: (self._origins.get(key, end)[0]*(1-ratio)+end[0]*ratio,
                  self._origins.get(key, end)[1]*(1-ratio)+end[1]*ratio)
            for key,end in self._destinations.items()
        }
        self.map_item.update()
        if ratio >= 1:
            self.animation.stop()

    def set_map(self, scene, snapshot=None, heatmap=None, fit=False):
        old_scene, old_snapshot = self.map_item.scene_data, self.map_item.snapshot
        if old_scene is None or (old_scene.width,old_scene.height) != (scene.width,scene.height):
            self.map_item.prepareGeometryChange()
        new_step = snapshot is not None and (old_snapshot is None or
            (old_snapshot.run_id, old_snapshot.step_index) != (snapshot.run_id,snapshot.step_index))
        if new_step:
            now = monotonic()
            same_run = old_snapshot is not None and old_snapshot.run_id == snapshot.run_id
            previous = {a.agent_id:(a.x,a.y) for a in old_snapshot.active_positions} if same_run else {}
            self._destinations = {a.agent_id:(a.x,a.y) for a in snapshot.active_positions}
            self._origins, self.map_item.trails = {}, {}
            for key,end in self._destinations.items():
                origin = previous.get(key,end)
                # Interpolate only a legal one-cell move, never through walls at high speed.
                if abs(origin[0]-end[0])+abs(origin[1]-end[1]) == 1:
                    rendered = self.map_item.render_positions.get(key,origin)
                    on_segment = (min(origin[0],end[0]) <= rendered[0] <= max(origin[0],end[0]) and
                                  min(origin[1],end[1]) <= rendered[1] <= max(origin[1],end[1]))
                    self._origins[key] = rendered if on_segment else origin
                    self.map_item.trails[key] = origin
            self._animation_start = now
            self._animation_duration = max(.025,min(.14,now-self._received_at))
            self._received_at = now
            self.animation.start()
            self._animate()
        elif snapshot is None:
            self.animation.stop()
            self.map_item.render_positions = {}
            self.map_item.trails = {}
        self.map_item.scene_data, self.map_item.snapshot = scene, snapshot
        self.map_item.heatmap = heatmap
        self.setSceneRect(self.map_item.boundingRect())
        self.map_item.update()
        if fit:
            self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def wheelEvent(self, event):
        if .2 < self.transform().m11() * (1.15 if event.angleDelta().y() > 0 else 1/1.15) < 4:
            factor = 1.15 if event.angleDelta().y() > 0 else 1/1.15
            self.scale(factor, factor)
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            self._pan = event.position()
            event.accept()
        elif self.editable and event.button() == Qt.MouseButton.LeftButton:
            p = self.mapToScene(event.position().toPoint())
            self.edit.emit(int(p.x()//20), int(p.y()//20))
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.MouseButton.MiddleButton and hasattr(self, '_pan'):
            delta = event.position() - self._pan
            self._pan = event.position()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value()-int(delta.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value()-int(delta.y()))
        elif self.editable and event.buttons() & Qt.MouseButton.LeftButton:
            p = self.mapToScene(event.position().toPoint())
            self.edit.emit(int(p.x()//20), int(p.y()//20))
        else:
            super().mouseMoveEvent(event)
