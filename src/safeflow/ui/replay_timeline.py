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


class ReplayTimeline(QSlider):
    event_requested = Signal(int, bool)
    INSET = 9
    MARKER_Y = 10
    TRACK_Y = 27

    def __init__(self):
        super().__init__(Qt.Orientation.Horizontal)
        self.events = ()
        self.setFixedHeight(37)
        self.setTracking(False)
        self.setMouseTracking(True)
        self.setAccessibleName('回放时间轴（秒）')
        self.setToolTip('拖动回看。点击标记跳到事件后，右键可选择事件前后。')
        self.sliderMoved.connect(self.update)
        self.valueChanged.connect(self.update)

    def set_events(self,events):
        if self.events != events:
            self.events=events
            self.update()

    def position_x(self,centiseconds):
        span=max(1,self.width()-2*self.INSET)
        return self.INSET+span*centiseconds/max(1,self.maximum())

    def event_position(self,index):
        return QPointF(self.position_x(100*self.events[index].time_s),self.MARKER_Y).toPoint()

    def events_at(self,point):
        if point.y()>self.MARKER_Y+11:
            return []
        return [i for i in range(len(self.events)) if abs(self.event_position(i).x()-point.x())<=10]

    def paintEvent(self,event):
        painter=QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        x1,x2=self.INSET,self.width()-self.INSET
        head=self.position_x(self.sliderPosition())
        y=self.TRACK_Y
        stroke=QPen(QColor('#c3d1e2'),4)
        stroke.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(stroke)
        painter.drawLine(QPointF(x1,y),QPointF(x2,y))
        stroke.setColor(QColor('#2459b6'))
        painter.setPen(stroke)
        if self.isEnabled():
            painter.drawLine(QPointF(x1,y),QPointF(head,y))
        for index,point in enumerate(self.events):
            x=self.event_position(index).x()
            painter.setPen(QPen(point.color,1))
            painter.drawLine(QPointF(x,self.MARKER_Y),QPointF(x,y-3))
            painter.setBrush(point.color if point.after_s is not None else QColor('white'))
            painter.drawPolygon(QPolygonF([
                QPointF(x,self.MARKER_Y-5),QPointF(x+5,self.MARKER_Y),
                QPointF(x,self.MARKER_Y+5),QPointF(x-5,self.MARKER_Y),
            ]))
        painter.setPen(QPen(QColor('#2459b6' if self.isEnabled() else '#94a3b8'),2))
        painter.setBrush(QColor('white'))
        painter.drawEllipse(QPointF(head,y),6,6)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor('#2459b6'),1,Qt.PenStyle.DotLine))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1,1,-1,-1),3,3)

    def event_menu(self,indices,global_position):
        show_event_menu(self,(self.events[i] for i in indices),global_position,self.request_event)

    def request_event(self,event_id,after):
        for index,event in enumerate(self.events):
            if event.event_id==event_id:
                self.event_requested.emit(index,after)
                return

    def contextMenuEvent(self,event):
        indices=(range(len(self.events)) if event.reason()==event.Reason.Keyboard else self.events_at(event.pos()))
        if indices and self.isEnabled():
            self.event_menu(indices,event.globalPos())
            event.accept()
        else:
            super().contextMenuEvent(event)

    def move_playhead(self,x):
        span=max(1,self.width()-2*self.INSET)
        self.setSliderPosition(round((x-self.INSET)*self.maximum()/span))

    def mousePressEvent(self,event):
        if event.button()!=Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        indices=self.events_at(event.position())
        if len(indices)==1:
            self.event_requested.emit(indices[0],True)
        elif indices:
            self.event_menu(indices,event.globalPosition().toPoint())
        else:
            self.setSliderDown(True)
            self.move_playhead(event.position().x())
        event.accept()

    def mouseMoveEvent(self,event):
        if self.isSliderDown():
            self.move_playhead(event.position().x())
            return
        indices=self.events_at(event.position())
        if indices:
            labels='\n'.join(self.events[i].label for i in indices)
            QToolTip.showText(event.globalPosition().toPoint(),labels+'\n右键选择事件前后',self)
        else:
            QToolTip.hideText()

    def mouseReleaseEvent(self,event):
        if event.button()==Qt.MouseButton.LeftButton and self.isSliderDown():
            self.move_playhead(event.position().x())
            self.setSliderDown(False)
        event.accept()


class ExitEventOverview(QWidget):
    """Show the time and exit for each planned or recorded event."""

    event_requested = Signal(str, bool)
    ROW_TOP = 25
    AXIS_HEIGHT = 21
    ROW_HEIGHT = 16

    def __init__(self):
        super().__init__()
        self.exits=()
        self.events=()
        self.time_s=0.
        self.duration=0.
        self.interactive=False
        self.setMinimumHeight(57)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setAccessibleName('出口事件分布')

    def set_frame(self,exits,events,time_s,duration,*,interactive=False):
        if self.events!=events or self.interactive!=interactive:
            lines=[event.label for event in events]
            if lines and interactive:
                lines.insert(0,'点击圆点跳转 · 右键选择事件前后或查看全部事件')
            self.setToolTip('\n'.join(lines) if lines else '无出口事件')
        state=(exits,events,time_s,duration,interactive)
        if state!=(self.exits,self.events,self.time_s,self.duration,self.interactive):
            self.exits,self.events,self.time_s,self.duration,self.interactive=state
            self.update()

    def visible_exits(self):
        count=max(1,(self.height()-self.ROW_TOP-self.AXIS_HEIGHT)//self.ROW_HEIGHT)
        changed={point.exit_id for point in self.events if point.changes_state}
        scheduled={point.exit_id for point in self.events}
        return tuple(sorted(self.exits,key=lambda entry:(entry[0] not in changed,entry[0] not in scheduled))[:count])

    def heading(self):
        title='出口时序' if self.events else '出口时序 · 无变更'
        omitted=len(self.exits)-len(self.visible_exits())
        return f'{title} · 另 {omitted} 个出口' if omitted else title

    def plot_bounds(self):
        return min(96,self.width()//3),self.width()-12,self.ROW_TOP,self.height()-self.AXIS_HEIGHT

    def marker_positions(self):
        start,end,top,bottom=self.plot_bounds()
        exits=self.visible_exits()
        rows={exit_id:round(top+(i+.5)*(bottom-top)/len(exits)) for i,(exit_id,_) in enumerate(exits)}
        horizon=max(1.,self.duration,self.time_s)
        return [(event,QPointF(start+(end-start)*event.time_s/horizon,rows[event.exit_id]))
                for event in self.events if event.exit_id in rows]

    def events_at(self,point):
        return [event for event,marker in self.marker_positions()
                if abs(marker.x()-point.x())<=10 and abs(marker.y()-point.y())<=9]

    def mousePressEvent(self,event):
        if self.interactive and event.button()==Qt.MouseButton.LeftButton:
            matches=self.events_at(event.position())
            if len(matches)==1:
                self.event_requested.emit(matches[0].event_id,True)
            elif matches:
                show_event_menu(self,matches,event.globalPosition().toPoint(),self.event_requested.emit)
            else:
                return super().mousePressEvent(event)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self,event):
        cursor=Qt.CursorShape.PointingHandCursor if self.interactive and self.events_at(event.position()) else Qt.CursorShape.ArrowCursor
        self.setCursor(cursor)

    def contextMenuEvent(self,event):
        if self.interactive and self.events:
            matches=self.events_at(event.pos()) if event.reason()!=event.Reason.Keyboard else []
            show_event_menu(self,matches or self.events,event.globalPos(),self.event_requested.emit)
            event.accept()
            return
        super().contextMenuEvent(event)

    def paintEvent(self,event):
        painter=QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor('#f1f5fa'))
        painter.drawRoundedRect(QRectF(self.rect()),5,5)
        font=painter.font()
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(QColor('#334155'))
        painter.drawText(9,17,self.heading())
        if not self.exits:
            return
        start,end,top,bottom=self.plot_bounds()
        span=end-start
        horizon=max(1.,self.duration,self.time_s)
        divisions=max(1,span//80+1)
        for index in range(divisions+1):
            x=round(start+index*span/divisions)
            painter.setPen(QColor('#d8e3ef'))
            painter.drawLine(x,top,x,bottom)
        if self.duration or self.time_s:
            painter.setPen(QColor('#475569'))
            painter.drawText(start,bottom+15,'0')
            end_label=f'{horizon:.2f} 秒'
            painter.drawText(end-painter.fontMetrics().horizontalAdvance(end_label),bottom+15,end_label)
        exits=self.visible_exits()
        height=(bottom-top)/len(exits)
        for index,(exit_id,name) in enumerate(exits):
            y=round(top+(index+.5)*height)
            points=[point for point in self.events if point.exit_id==exit_id and point.changes_state]
            previous,opened=0.,True
            for at,reopens in [(point.time_s,point.reopens) for point in points]+[(horizon,True)]:
                color='#afcfc6' if opened else '#e0adb0'
                painter.setPen(QPen(QColor(color),4))
                painter.drawLine(QPointF(start+span*previous/horizon,y),QPointF(start+span*at/horizon,y))
                previous,opened=at,reopens
            painter.setPen(QColor('#475569'))
            painter.drawText(9,y+4,painter.fontMetrics().elidedText(name,Qt.TextElideMode.ElideRight,start-15))
        if self.time_s or self.duration:
            x=round(start+span*self.time_s/horizon)
            painter.setPen(QColor('#6885a8'))
            painter.drawLine(x,top,x,bottom)
        for point,marker in self.marker_positions():
            painter.setPen(QPen(point.color,1))
            painter.setBrush(point.color if point.after_s is not None else QColor('white'))
            painter.drawEllipse(marker,4,4)
