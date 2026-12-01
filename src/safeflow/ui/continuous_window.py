"""Qt workbench for the independently versioned metre-based engine."""
import csv
import math
import queue
import sys
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import lru_cache
from html import escape
from pathlib import Path
from PySide6.QtCore import QEvent, Qt, QTimer, QRectF, QPointF, QSignalBlocker
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeySequence, QPainter, QPen, QPolygonF, QShortcut
from PySide6.QtWidgets import (QMainWindow,QWidget,QVBoxLayout,QHBoxLayout,QPushButton,QLabel,QComboBox,
    QFileDialog,QMessageBox,QGraphicsView,QGraphicsScene,QGraphicsItem,QSplitter,QTabWidget,QTableWidget,
    QTableWidgetItem,QCheckBox,QHeaderView,QApplication,QProgressBar,QFrame,QGridLayout,QMenu,QSizePolicy,
    QStyle,QStyleOptionButton,QToolButton,QBoxLayout)
import pyqtgraph as pg
from .continuous_services import (
    COMPARISON_REPLAY_FILE, DIAGNOSTIC_TABLES, TERMINAL_NAMES, RunRecord, asset_root, checked_diagnostics,
    comparison_end_time, comparison_issues, comparison_summary, completion_text, export_result, initial_difference, mobile_completion,
    export_comparison_replay, number, policy_color, policy_name, read_history_package,
    read_local_trajectory, report_html,
)
from .theme import apply_light_theme
from .fonts import ensure_font
from .map_labels import layout_wall_labels
from .replay_timeline import ExitEventOverview, ReplayEvent, ReplayTimeline
from .workbench_views import WorkbenchViews
from ..storage.files import atomic_text,load_scenario
from ..storage.codec import dumps,loads
from ..continuous.codec import scenario_from_dict
from ..continuous.models import from_grid_scenario
from ..continuous.engine import validate

ROOT=asset_root()
sys.path.insert(0,str(ROOT/'scripts'))
import demo_support
import demo_playback
import demo_trajectory
demo_support.ROOT=demo_playback.ROOT=demo_trajectory.ROOT=ROOT
from demo_support import configure_policy,load_inputs
from demo_playback import PlaybackWorker
from demo_trajectory import load_portable_trajectory

POLICIES=('B-v2','nearest','B-v1')
MODES=('预计算回放','现场重算')
EXIT_COLORS=('#245dc1','#b85413','#784bb1','#077c83','#9d375e','#766122')
CLOSURE_SCENE='desktop-r5/three-exit-closure.json'
DEFAULT_CONFIG=ROOT/'scenarios/continuous/demo-config.json'
DOOR_ALIAS_PRESETS={
    'interface-check':'interface-check/scenario.json',
    'continuous-single':'single-person.json',
}
DOOR_ALIASES={'left':'左门','right':'右门'}
DOOR_SIDES={'left':'左墙','right':'右墙','top':'上墙','bottom':'下墙'}
MAP_UNITS_PER_METRE=40
CURVE_TAB, RESULTS_TAB, DIAGNOSTICS_TAB=range(3)

from desktop_live import LiveWorker


def exit_colors(scene):
    return {
        key: EXIT_COLORS[i] if i<len(EXIT_COLORS) else QColor.fromHsvF((i*.618)%1,.68,.65).name()
        for i,key in enumerate(sorted(e.exit_id for e in scene.exits))
    }


@lru_cache(maxsize=len(DOOR_ALIAS_PRESETS))
def door_alias_preset(filename):
    return scenario_from_dict(loads((DEFAULT_CONFIG.parent/filename).read_text(encoding='utf-8-sig')))


def exit_display_names(scene):
    filename=DOOR_ALIAS_PRESETS.get(scene.scenario_id)
    aliases=DOOR_ALIASES if filename and scene==door_alias_preset(filename) else {}
    return {exit_.exit_id:aliases.get(exit_.exit_id,exit_.exit_id) for exit_ in scene.exits}


class SingleLineLabel(QLabel):
    """Keep full text available without letting imported names resize the workbench."""

    def __init__(self, text=''):
        super().__init__(text)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        self.setToolTip(text)

    def setText(self,text):
        super().setText(text)
        self.setToolTip(text)

    def paintEvent(self,event):
        painter=QPainter(self)
        rect=self.contentsRect()
        text=self.fontMetrics().elidedText(self.text().replace('\n',' · '),Qt.TextElideMode.ElideRight,rect.width())
        painter.setPen(self.palette().windowText().color())
        painter.drawText(rect,Qt.AlignmentFlag.AlignVCenter|Qt.AlignmentFlag.AlignLeft,text)


class WorkbenchCheckBox(QCheckBox):
    def paintEvent(self,event):
        super().paintEvent(event)
        if not self.isChecked():
            return
        option=QStyleOptionButton()
        self.initStyleOption(option)
        rect=self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator,option,self)
        x,y=rect.center().x(),rect.center().y()
        painter=QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor('white'),1.7))
        painter.drawPolyline(QPolygonF([QPointF(x-4,y),QPointF(x-1,y+3),QPointF(x+4,y-3)]))


class PhysicalMap(QGraphicsItem):
    def __init__(self):
        super().__init__(); self.data=None; self.snapshot=None; self.opened=(); self.heat=False
    def room_rect(self):
        if not self.data:
            return QRectF()
        return QRectF(0,0,self.data.width_m*MAP_UNITS_PER_METRE,
                      self.data.height_m*MAP_UNITS_PER_METRE)

    def boundingRect(self):
        room=self.room_rect()
        return room.adjusted(-24,-50,24,68) if not room.isEmpty() else room

    def exit_segment(self,exit_):
        room=self.room_rect()
        start=exit_.start_m*MAP_UNITS_PER_METRE
        end=exit_.end_m*MAP_UNITS_PER_METRE
        if exit_.side in ('top','bottom'):
            y=room.top() if exit_.side=='top' else room.bottom()
            return QPointF(start,y),QPointF(end,y)
        x=room.left() if exit_.side=='left' else room.right()
        return QPointF(x,start),QPointF(x,end)

    def paint(self,painter,option,widget=None):
        s=self.data
        if not s:return
        painter.fillRect(QRectF(0,0,s.width_m*40,s.height_m*40),QColor('#f8fafc'))
        painter.setPen(QPen(QColor('#c2cfe0'),1.4));painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(QRectF(0,0,s.width_m*40,s.height_m*40))
        if self.heat and self.snapshot:
            h=self.snapshot.density_cell_size_m*40
            for y,row in enumerate(self.snapshot.density):
                for x,v in enumerate(row):
                    if v is not None:painter.fillRect(QRectF(x*h,y*h,h,h),QColor.fromHsvF((1-min(1,v/4))*.6,.4,1))
        for wall in s.walls:painter.fillRect(QRectF(wall.left_m*40,wall.top_m*40,(wall.right_m-wall.left_m)*40,(wall.bottom_m-wall.top_m)*40),QColor('#394b63'))
        colors=exit_colors(s)
        for e in s.exits:
            opened=e.exit_id in self.opened
            color=QColor(colors[e.exit_id] if opened else '#ae3038')
            pen=QPen(color,4)
            pen.setCosmetic(True)
            if not opened:pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawLine(*self.exit_segment(e))
        people=self.snapshot.active_positions if self.snapshot else s.agents
        reaction={a.agent_id:a.reaction_time_s for a in s.agents}
        now=self.snapshot.time_s if self.snapshot else 0.
        stationary={a.agent_id for a in s.agents if a.desired_speed_m_s==0}
        for a in people:
            radius=a.radius_m*40
            waiting=now < reaction.get(a.agent_id,0.)
            center=QPointF(a.x_m*40,a.y_m*40)
            target=getattr(a,'target_exit_id',None)
            if a.agent_id in stationary:
                painter.setPen(QPen(QColor('white'),1))
                painter.setBrush(QColor('#475569'))
                painter.drawRect(QRectF(center.x()-radius,center.y()-radius,2*radius,2*radius))
            elif waiting:
                painter.setPen(QPen(QColor('#7d5212'),1.5))
                painter.setBrush(QColor('#ffda85'))
                painter.drawPolygon(QPolygonF([center+offset for offset in (
                    QPointF(0,-radius),QPointF(radius,0),QPointF(0,radius),QPointF(-radius,0))]))
            else:
                painter.setPen(QPen(QColor('white' if target else '#475569'),1.4))
                painter.setBrush(QColor(colors[target]) if target in colors else Qt.BrushStyle.NoBrush)
                painter.drawEllipse(center,radius,radius)


class PhysicalView(QGraphicsView):
    LABEL_HEIGHT=20
    LABEL_GAP=5
    SCALE_HEIGHT=31

    def __init__(self,map_item):
        super().__init__()
        self.map_item=map_item
        self.label_width=None
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.ruler=MapRuler(self)
        self.setViewportMargins(0,0,0,self.SCALE_HEIGHT)

    def label_font(self):
        font=self.font()
        font.setPixelSize(12)
        font.setBold(True)
        return font

    def door_labels(self):
        metrics=QFontMetrics(self.label_font())
        width=self.label_width or self.default_label_width()
        names=exit_display_names(self.map_item.data)
        for exit_ in self.map_item.data.exits:
            text=metrics.elidedText(names[exit_.exit_id],Qt.TextElideMode.ElideRight,width)
            yield exit_,text,metrics.horizontalAdvance(text)+10

    def default_label_width(self):
        return max(12,min(120,self.viewport().width()//4-10))

    def door_annotation_groups(self,transform):
        viewport=QRectF(self.viewport().rect()).adjusted(1,1,-1,-1)
        groups={side:[] for side in DOOR_SIDES}
        for exit_,text,width in self.door_labels():
            p1,p2=self.map_item.exit_segment(exit_)
            position=transform.map((p1+p2)/2)
            if viewport.contains(position):
                groups[exit_.side].append((exit_.exit_id,text,position,width))
        return viewport,groups

    def exit_label_layout(self,transform=None):
        if not self.map_item.data:
            return
        transform=self.viewportTransform() if transform is None else transform
        viewport,groups=self.door_annotation_groups(transform)
        for side,labels in groups.items():
            for annotation in layout_wall_labels(side,labels,viewport,self.LABEL_HEIGHT,self.LABEL_GAP):
                if viewport.contains(annotation.rect):
                    yield annotation

    def exit_annotations(self,transform=None):
        for label in self.exit_label_layout(transform):
            yield label.exit_id,label.text,label.rect

    def fit_scene(self):
        room=self.map_item.room_rect()
        if room.isEmpty():
            self.setSceneRect(room)
            return
        self.label_width=self.default_label_width()
        while True:
            base=dict.fromkeys(DOOR_SIDES,6)
            for exit_,_,width in self.door_labels():
                size=width if exit_.side in ('left','right') else self.LABEL_HEIGHT
                base[exit_.side]=max(base[exit_.side],size+self.LABEL_GAP+4)
            margins=base.copy()
            while self.fit_room(room,margins):
                viewport,groups=self.door_annotation_groups(self.viewportTransform())
                required=margins.copy()
                for side,labels in groups.items():
                    annotations=layout_wall_labels(side,labels,viewport,self.LABEL_HEIGHT,self.LABEL_GAP)
                    required[side]=max(margins[side],max((label.outset+4 for label in annotations),default=0))
                if required==margins:
                    return
                margins=required
            if self.label_width<=12:
                self.fit_room(room,base)
                return
            self.label_width=max(12,self.label_width*3//4)

    def fit_room(self,room,margins):
        left,top,right,bottom=(margins[side] for side in ('left','top','right','bottom'))
        width=self.viewport().width()-left-right-4
        height=self.viewport().height()-top-bottom-4
        if min(width,height)<12:
            return False
        scale=min(width/room.width(),height/room.height())
        bounds=room.adjusted(-left/scale,-top/scale,right/scale,bottom/scale)
        self.setSceneRect(bounds)
        self.fitInView(bounds,Qt.AspectRatioMode.KeepAspectRatio)
        self.fitted_scale=self.transform().m11()
        self.ruler.update()
        return True

    def wheelEvent(self,event):
        steps=event.angleDelta().y()/120
        if steps and getattr(self,'fitted_scale',0):
            current=self.transform().m11()
            limit=self.fitted_scale
            target=min(6*limit,max(limit,current*1.2**steps))
            if target==limit:
                self.fit_scene()
            else:
                self.scale(target/current,target/current)
                self.ruler.update()
            event.accept()
        else:
            super().wheelEvent(event)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        frame=self.frameWidth()
        self.ruler.setGeometry(frame,self.height()-frame-self.SCALE_HEIGHT,
                               max(0,self.width()-2*frame),self.SCALE_HEIGHT)
        self.fit_scene()

    def drawForeground(self,painter,rect):
        super().drawForeground(painter,rect)
        if not self.map_item.data:
            return
        colors=exit_colors(self.map_item.data)
        transform=painter.worldTransform()
        painter.save()
        painter.resetTransform()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(self.label_font())
        labels=list(self.exit_label_layout(transform))
        pen_colors={label.exit_id:QColor(colors[label.exit_id] if label.exit_id in self.map_item.opened else '#ae3038')
                    for label in labels}
        for label in labels:
            if label.leader:
                painter.setPen(QPen(pen_colors[label.exit_id],1.3))
                painter.drawPolyline(QPolygonF(label.leader))
        for label in labels:
            painter.setPen(QPen(pen_colors[label.exit_id],1))
            painter.setBrush(QColor(255,255,255,235))
            painter.drawRoundedRect(label.rect,4,4)
            painter.drawText(label.rect,Qt.AlignmentFlag.AlignCenter,label.text)
        painter.restore()


class MapRuler(QWidget):
    def __init__(self,view):
        super().__init__(view)
        self.view=view
        self.setAccessibleName('地图比例尺')

    def paintEvent(self,event):
        painter=QPainter(self)
        painter.fillRect(self.rect(),self.view.backgroundBrush())
        if not self.view.map_item.data or self.width()<60:
            return
        pixels_per_metre=self.view.transform().m11()*MAP_UNITS_PER_METRE
        target=min(116,self.width()-52)/pixels_per_metre
        decade=10**math.floor(math.log10(target))
        metres=max(step*decade for step in (1,2,5) if step*decade<=target)
        length=round(metres*pixels_per_metre)
        x,y=10,self.height()-7
        font=painter.font()
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255,255,255,240))
        painter.drawRoundedRect(QRectF(x-6,y-19,length+42,25),4,4)
        painter.setPen(QPen(QColor('#334155'),1))
        painter.drawLine(x,y,x+length,y)
        for offset,label in ((0,'0'),(length//2,f'{metres/2:g}'),(length,f'{metres:g} 米')):
            painter.drawLine(x+offset,y-4,x+offset,y+3)
            painter.drawText(x+offset,y-8,label)


class ReplayTools(QWidget):
    """Use the space next to the map legend when both controls fit."""

    def __init__(self,legend,controls):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        layout=QBoxLayout(QBoxLayout.Direction.TopToBottom,self)
        layout.setContentsMargins(0,0,0,0)
        layout.setSpacing(6)
        layout.addWidget(legend,alignment=Qt.AlignmentFlag.AlignTop|Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(controls,1,Qt.AlignmentFlag.AlignTop)

    def resizeEvent(self,event):
        direction=QBoxLayout.Direction.LeftToRight if event.size().width()>=405 else QBoxLayout.Direction.TopToBottom
        if self.layout().direction()!=direction:
            self.layout().setDirection(direction)
        super().resizeEvent(event)


class MapArea(QWidget):
    """Recompute the drawing width after the view receives its actual height."""

    TOOLS_WIDTH=232

    def __init__(self,view,details):
        super().__init__()
        self.view=view
        self.scene_aspect=1.
        self.fit_timer=QTimer(self)
        self.fit_timer.setSingleShot(True)
        self.fit_timer.timeout.connect(self.fit_scene)
        self.view.installEventFilter(self)
        details.setMinimumWidth(self.TOOLS_WIDTH)
        layout=QHBoxLayout(self)
        layout.setContentsMargins(0,0,0,0)
        layout.setSpacing(12)
        layout.addWidget(view)
        layout.addWidget(details,1)

    def available_view_width(self):
        return max(1,self.width()-self.TOOLS_WIDTH-self.layout().spacing())

    def fit_scene(self):
        bounds=self.view.sceneRect()
        if bounds.isEmpty():
            return
        frame=2*self.view.frameWidth()
        fitted=round(max(1,self.view.height()-frame)*self.scene_aspect)+frame
        target=min(self.available_view_width(),fitted)
        if target!=self.view.width() or self.view.minimumWidth()!=target:
            self.view.setFixedWidth(target)

    def eventFilter(self,watched,event):
        if event.type()==QEvent.Type.Resize and event.size().height()!=event.oldSize().height():
            self.fit_timer.start(0)
        return super().eventFilter(watched,event)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.fit_timer.start(0)


class ChartAxis(pg.AxisItem):
    def boundingRect(self):
        rect=super().boundingRect()
        if getattr(self,'grid',False) is False:
            return rect
        metrics=QFontMetrics(self.style['tickFont'] or QApplication.font())
        # With a grid, pyqtgraph clips labels that extend across the origin.
        if self.orientation=='bottom':
            return rect.adjusted(-metrics.horizontalAdvance('0'),0,0,0)
        return rect.adjusted(0,0,0,metrics.height())


class PeopleAxis(ChartAxis):
    def tickValues(self,minimum,maximum,size):
        levels=super().tickValues(minimum,maximum,size)
        return [(spacing,values) for spacing,values in levels if spacing>=1]

    def tickStrings(self,values,scale,spacing):
        return [str(round(value)) if abs(value-round(value))<1e-8 else '' for value in values]


class ResultsTable(QTableWidget):
    def fit_columns(self):
        header=self.horizontalHeader()
        widths=[max(header.minimumSectionSize(),header.sectionSizeHint(i),self.sizeHintForColumn(i))
                for i in range(self.columnCount())]
        if widths:
            extra,remainder=divmod(max(0,self.viewport().width()-sum(widths)),len(widths))
            for i,width in enumerate(widths):
                self.setColumnWidth(i,width+extra+(i<remainder))

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.fit_columns()


class ContinuousWindow(QMainWindow):
    def __init__(self,output_root=None):
        super().__init__();ensure_font(QApplication.instance())
        self.setWindowTitle('SafeFlow · 全景疏散工作台 R6.2')
        self.resize(1440,900)
        self.setMinimumSize(780,460)
        from PySide6.QtCore import QStandardPaths
        self.output=Path(output_root) if output_root else Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation))/'continuous'
        self.worker=None;self.retiring={};self.generation=0;self.last_frame=None
        self.results=[];self.records={};self.active_record=None;self.history_id=None
        self.pairs={};self.last_import=None;self.comparison_note='';self.trace_order=[]
        self.pair_times={}
        self.pair_bookmarks={}
        self.group_recorded_times={}
        self.active_pair=None
        self.history_pair=None
        self.custom=None;self.editors=[];self.closing=False;self.cancel_wait=0
        self.close_approved=False
        self.close_prompt_open=False
        self.discard_on_close=set()
        self.pair_input=None;self.pair_first=None;self.active_settings=None;self.active_policy='nearest'
        self.play_requested=False;self.engaged=False;self.settings_pending=False;self.failed_save=None
        self.setup_note=''
        self.file_executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='SafeFlow-files')
        self.file_job=None
        self.config_path=DEFAULT_CONFIG
        self.config_source='预设配置'
        central=QWidget()
        self.setCentralWidget(central)
        layout=QVBoxLayout(central)
        layout.setContentsMargins(12,8,12,8)
        layout.setSpacing(8)
        layout.addWidget(self.build_toolbar())

        overview=QWidget()
        overview_layout=QHBoxLayout(overview)
        overview_layout.setContentsMargins(0,0,0,0)
        overview_layout.setSpacing(8)
        overview_layout.addWidget(self.build_map_card(),1)
        overview_layout.addWidget(self.build_monitor())
        self.workspace=QSplitter(Qt.Orientation.Vertical)
        self.workspace.setChildrenCollapsible(False)
        self.workspace.addWidget(overview)
        self.workspace.addWidget(self.build_results())
        self.workspace.setStretchFactor(0,3)
        self.workspace.setStretchFactor(1,2)

        self.compact_navigation=QWidget()
        self.compact_navigation_layout=QHBoxLayout(self.compact_navigation)
        self.compact_navigation_layout.setContentsMargins(0,0,0,0)
        self.demo_launch=QToolButton()
        self.demo_launch.setDefaultAction(self.demo_button)
        self.compact_navigation_layout.addWidget(self.demo_launch)
        export_launch=QToolButton()
        export_launch.setText('导出')
        export_launch.setMenu(self.export_menu)
        export_launch.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.compact_navigation_layout.addWidget(export_launch)
        self.section_select=QComboBox()
        self.section_select.setAccessibleName('工作区视图')
        self.section_select.addItems(['地图','结果','诊断'])
        self.compact_navigation_layout.addWidget(self.section_select)
        self.details=WorkbenchCheckBox('曲线与诊断')
        self.details.setChecked(True)
        self.compact_navigation_layout.addWidget(self.details)
        layout.addWidget(self.compact_navigation)
        layout.addWidget(self.workspace,1)

        status_bar=QFrame()
        status_bar.setObjectName('statusStrip')
        status_bar.setFixedHeight(24)
        status_layout=QHBoxLayout(status_bar)
        status_layout.setContentsMargins(8,0,8,0)
        self.status=SingleLineLabel('就绪')
        self.status_progress=QLabel('帧 0 / — · 仿真 0.00 秒')
        self.file_status=SingleLineLabel()
        self.file_progress=QProgressBar()
        self.file_progress.setAccessibleName('结果文件处理进度')
        self.file_progress.setRange(0,0)
        self.file_progress.setFixedSize(72,8)
        self.file_progress.hide()
        self.file_status.hide()
        status_layout.addWidget(self.status,1)
        status_layout.addWidget(self.file_status,1)
        status_layout.addWidget(self.file_progress)
        status_layout.addWidget(self.status_progress)
        layout.addWidget(status_bar)

        self.style_workbench()
        self.content_views=WorkbenchViews(self,overview,self.tabs,self.workspace,self.details,self.section_select,
                                          curve_tab=CURVE_TAB,diagnostic_tab=DIAGNOSTICS_TAB)
        self.content_views.compact_changed.connect(self.set_compact_controls)
        self.set_compact_controls(self.content_views.compact)
        self.scenes.currentIndexChanged.connect(self.select_scene)
        self.policy.currentIndexChanged.connect(self.settings_changed)
        self.mode.currentIndexChanged.connect(self.settings_changed)
        self.diagnose.toggled.connect(self.settings_changed)
        self.speed.currentIndexChanged.connect(lambda:self.command('speed',float(self.speed.currentText()[:-1])))
        self.heat.toggled.connect(self.toggle_heat)
        self.timeline.sliderPressed.connect(lambda:self.command('pause') if not self.visible_record() else None)
        self.timeline.valueChanged.connect(lambda value:self.seek(value/100))
        self.timeline.event_requested.connect(self.jump_event)
        self.recent.activated.connect(self.select_recent)
        self.pair_select.activated.connect(lambda row:self.review_result_row(row,0))
        self.group_select.activated.connect(self.select_group)
        self.details.toggled.connect(self.update_summary_visibility)
        self.tabs.currentChanged.connect(self.update_summary_visibility)
        self.shortcuts=[
            QShortcut(QKeySequence(sequence),self,callback)
            for sequence,callback in (
                ('Ctrl+Space',self.primary_action),('Ctrl+Right',self.step_button.click),
                ('Ctrl+0',self.view.fit_scene),('Ctrl+D',self.heat.click),
            )
        ]
        self.poller=QTimer(self)
        self.poller.setTimerType(Qt.TimerType.PreciseTimer)
        self.poller.timeout.connect(self.poll)
        self.poller.start(16)
        self.reset()

    def build_toolbar(self):
        toolbar=QWidget()
        toolbar.setFixedHeight(44)
        toolbar_layout=QHBoxLayout(toolbar)
        toolbar_layout.setContentsMargins(0,0,0,0)
        toolbar_layout.setSpacing(8)
        title=SingleLineLabel('SafeFlow 全景疏散工作台')
        title.setObjectName('workbenchTitle')
        title.setSizePolicy(QSizePolicy.Policy.Preferred,QSizePolicy.Policy.Preferred)
        title.setMinimumWidth(70)
        toolbar_layout.addWidget(title)
        toolbar_layout.addSpacing(8)

        self.settings_bar=QWidget()
        self.settings_bar.setObjectName('runSettings')
        line=QHBoxLayout(self.settings_bar)
        line.setContentsMargins(0,0,0,0)
        line.setSpacing(8)
        self.scenes=QComboBox()
        self.scenes.addItems(['教室 · 200 人','报告厅 · 300 人','窄通道 · 100 人','联调 · 6 人','单人验证'])
        self.scene_files=['classroom-200.json','auditorium-300.json','bottleneck-100.json','interface-check/scenario.json','single-person.json']
        for label,name in [
            ('反应延迟 · 8 人','desktop-r5/reaction-delay-8.json'),
            ('三出口关闭演示',CLOSURE_SCENE),
        ]:
            if (ROOT/'scenarios/continuous'/name).is_file():
                self.scenes.addItem(label)
                self.scene_files.append(name)
        for label,name in [
            ('混合人群 · 12 人','mixed-population-12.json'),
            ('静止障碍 · 13 人','mixed-stationary-13.json'),
            ('出口关闭与重开','exit-cycles-12.json'),
        ]:
            self.scenes.addItem(label)
            self.scene_files.append(name)
        self.scenes.setPlaceholderText('自定义场景')
        self.policy=QComboBox()
        self.policy.addItems([policy_name(policy) for policy in POLICIES])
        self.policy.setCurrentIndex(1)
        self.mode=QComboBox()
        self.mode.addItems(MODES)
        self.speed=QComboBox()
        self.speed.addItems(['0.5×','1×','2×','5×','10×'])
        self.speed.setCurrentIndex(1)
        self.parameter_labels=[]
        self.workbench_title=title
        for control,short_label,accessible_label,tooltip in [
            (self.scenes,'场景','场景','选择疏散场景'),
            (self.policy,'策略','策略','选择人员的出口分配策略'),
            (self.mode,'模式','运行方式','预计算回放可拖动时间轴。现场重算可保存完整诊断。'),
            (self.speed,'速度','播放速度','调整播放或计算的推进速度'),
        ]:
            field=QHBoxLayout()
            field.setSpacing(4)
            label=QLabel(short_label)
            label.setObjectName('secondary')
            label.setBuddy(control)
            self.parameter_labels.append(label)
            field.addWidget(label)
            control.setAccessibleName(accessible_label)
            control.setToolTip(tooltip)
            field.addWidget(control)
            line.addLayout(field)
        self.scenes.setMinimumWidth(133)
        line.addStretch()
        line.addSpacing(8)
        self.primary=self.make_button(line,'开始仿真',lambda:self.command('play'),'开始或继续仿真（Ctrl+空格）')
        self.primary.setObjectName('primaryButton')
        self.primary.setFixedHeight(36)
        self.pause_button=self.make_button(line,'暂停',lambda:self.command('pause'),'暂停仿真（Ctrl+空格）')
        self.step_button=self.make_button(line,'单步',lambda:self.command('step'),'向前推进一步（Ctrl+→）')
        toolbar_layout.addWidget(self.settings_bar,1)

        self.history_bar=QWidget()
        history=QHBoxLayout(self.history_bar)
        history.setContentsMargins(0,0,0,0)
        self.history_label=SingleLineLabel()
        history.addWidget(self.history_label,1)
        self.make_button(history,'返回当前运行',self.return_to_run,'退出历史回看，返回当前运行')
        self.history_new=self.make_button(history,'用此场景新建仿真',self.new_from_history,'将历史场景和配置应用到新的仿真')
        toolbar_layout.addWidget(self.history_bar,1)
        toolbar_layout.addSpacing(8)
        menu=self.make_menu(toolbar_layout,'更多','运行选项、文件与工具')
        self.new_button=menu.addAction('按新设置运行',self.start_new)
        self.pair_button=menu.addAction('运行 A / B-v2 对照',self.start_comparison)
        self.demo_button=menu.addAction('关门 A / B 演示',self.start_closure_demo)
        self.reset_action=menu.addAction('重置为待运行',self.reset_current)
        self.cancel_button=menu.addAction('取消本次运行',self.cancel)
        menu.addSeparator()
        for label,callback in [
            ('打开连续场景',self.open_scene),('导入格网场景',self.import_grid),
            ('打开策略配置',self.open_config),('打开格网编辑器',self.open_editor),
            ('打开诊断 CSV',self.open_diagnostics),
            ('查看全部出口事件',self.open_event_details),
        ]:
            menu.addAction(label,callback)
        self.open_result_action=menu.addAction('打开历史结果或对照回放包',self.open_result)
        self.restore_config_action=menu.addAction('恢复预设配置',self.restore_config)
        return toolbar

    def build_map_card(self):
        card=QFrame()
        card.setObjectName('surface')
        card.setMinimumWidth(380)
        layout=QVBoxLayout(card)
        layout.setContentsMargins(12,12,12,12)
        layout.setSpacing(8)
        heading=QHBoxLayout()
        self.map_heading=heading
        heading.setSpacing(8)
        self.map_caption=SingleLineLabel('场景动画')
        self.map_caption.setObjectName('sectionTitle')
        heading.addWidget(self.map_caption,1)
        self.bookmark_button=QToolButton()
        self.bookmark_button.setAccessibleName('选择对照保存时刻')
        self.bookmark_menu=QMenu(self.bookmark_button)
        self.bookmark_menu.aboutToShow.connect(self.build_bookmark_menu)
        self.bookmark_button.setMenu(self.bookmark_menu)
        self.bookmark_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.bookmark_button.hide()
        heading.addWidget(self.bookmark_button)
        self.map=PhysicalMap()
        self.view=PhysicalView(self.map)
        self.view.setScene(QGraphicsScene(self))
        self.view.scene().addItem(self.map)
        self.view.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.view.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.view.setToolTip('滚动鼠标滚轮缩放，拖动地图平移')
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view.setBackgroundBrush(QColor('#e7eef7'))
        self.make_button(heading,'适应窗口',self.view.fit_scene,'让完整场景适应绘图区域（Ctrl+0）')
        self.heat=WorkbenchCheckBox('密度')
        self.heat.setToolTip('显示或隐藏人员密度色标（Ctrl+D）')
        heading.addWidget(self.heat)
        layout.addLayout(heading)

        details=QWidget()
        detail_layout=QVBoxLayout(details)
        detail_layout.setContentsMargins(0,0,0,0)
        detail_layout.setSpacing(6)
        tools=QWidget()
        self.legend_tools=tools
        tools.setFixedWidth(MapArea.TOOLS_WIDTH)
        tools_layout=QVBoxLayout(tools)
        tools_layout.setContentsMargins(0,0,0,0)
        tools_layout.setSpacing(6)
        legend_title=QLabel('地图图例')
        legend_title.setObjectName('sectionTitle')
        self.legend_title=legend_title
        tools_layout.addWidget(legend_title)
        self.map_legend=QLabel()
        self.map_legend.setObjectName('secondary')
        self.map_legend.setTextFormat(Qt.TextFormat.RichText)
        self.map_legend.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        tools_layout.addWidget(self.map_legend)
        self.density_legend=QLabel('0  —  4+ 人/米²')
        self.density_legend.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.density_legend.setObjectName('densityLegend')
        self.density_legend.setFixedWidth(176)
        self.density_legend.hide()
        tools_layout.addWidget(self.density_legend)
        controls=QWidget()
        controls_layout=QVBoxLayout(controls)
        controls_layout.setContentsMargins(0,0,0,0)
        controls_layout.setSpacing(6)
        time_row=QHBoxLayout()
        self.time_label=SingleLineLabel('0.00 秒')
        self.time_label.setObjectName('secondary')
        time_row.addWidget(self.time_label,1)
        self.end_button=self.make_button(time_row,'终态',self.jump_to_end,'跳到回放的最后一帧')
        controls_layout.addLayout(time_row)
        self.compact_summary=QLabel()
        self.compact_summary.setTextFormat(Qt.TextFormat.PlainText)
        self.compact_summary.setWordWrap(True)
        self.compact_summary.setObjectName('secondary')
        self.compact_summary.hide()
        controls_layout.addWidget(self.compact_summary)
        detail_layout.addWidget(ReplayTools(tools,controls))
        self.replay_divider=QFrame()
        self.replay_divider.setFixedHeight(1)
        self.replay_divider.setStyleSheet('background:#d8e3f0;')
        detail_layout.addWidget(self.replay_divider)
        self.exit_overview=ExitEventOverview()
        detail_layout.addWidget(self.exit_overview,1)
        self.map_area=MapArea(self.view,details)
        layout.addWidget(self.map_area,1)
        self.timeline=ReplayTimeline()
        self.exit_overview.event_requested.connect(self.timeline.request_event)
        layout.addWidget(self.timeline)
        return card

    def build_monitor(self):
        monitor=QFrame()
        monitor.setObjectName('surface')
        monitor.setFixedWidth(300)
        layout=QVBoxLayout(monitor)
        layout.setContentsMargins(12,10,12,10)
        layout.setSpacing(3)
        heading=QHBoxLayout()
        title=QLabel('当前帧人数')
        title.setObjectName('sectionTitle')
        heading.addWidget(title,1)
        self.stage=QLabel('就绪')
        self.stage.setObjectName('stageBadge')
        self.stage.setSizePolicy(QSizePolicy.Policy.Minimum,QSizePolicy.Policy.Preferred)
        heading.addWidget(self.stage)
        layout.addLayout(heading)

        self.progress=QProgressBar()
        self.progress.setRange(0,1000)
        self.progress.setFixedHeight(20)
        layout.addWidget(self.progress)
        numbers=QGridLayout()
        numbers.setSpacing(4)
        numbers.setColumnStretch(0,1)
        numbers.setColumnStretch(1,1)
        final_heading=QLabel('本次运行终态')
        final_heading.setObjectName('sectionTitle')
        numbers.addWidget(final_heading,1,0,1,2)
        self.kpis={'time':QLabel(self)}
        self.kpis['time'].hide()
        for index,(key,caption) in enumerate([
            ('out','已离场'),('remaining','场内'),('t95','T95（秒）'),('t100','T100（秒）'),
        ]):
            card=QFrame()
            card.setObjectName('metricCard')
            cell=QHBoxLayout(card)
            cell.setContentsMargins(6,4,6,4)
            cell.setSpacing(4)
            label=QLabel(caption)
            label.setObjectName('secondary')
            cell.addWidget(label)
            value=QLabel('—')
            value.setObjectName('metricValue' if index<2 else 'metricTime')
            value.setAccessibleName(caption)
            value.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter)
            cell.addWidget(value,1)
            numbers.addWidget(card,0 if index<2 else 2,index%2)
            self.kpis[key]=value
        layout.addLayout(numbers)

        self.exit_table=QTableWidget(0,4)
        self.exit_table.setHorizontalHeaderLabels(['出口','状态','场内分配','离场'])
        self.exit_table.horizontalHeaderItem(2).setToolTip(
            '当前仍在场内、被分配到该出口的人数；门口开关或策略切换后会重新分配。')
        self.configure_table(self.exit_table)
        self.exit_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.exit_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self.exit_table,1)
        self.event_label=SingleLineLabel('出口事件：—')
        self.event_label.setObjectName('secondary')
        self.event_label.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Fixed)
        layout.addWidget(self.event_label)
        layout.addStretch()

        self.diagnose=WorkbenchCheckBox('现场重算保存完整诊断')
        self.diagnose.setToolTip('现场重算时保存逐步分配、改道及出口记录')
        layout.addWidget(self.diagnose)
        self.monitor_footer=QWidget()
        footer=QHBoxLayout(self.monitor_footer)
        footer.setContentsMargins(0,0,0,0)
        self.config_label=SingleLineLabel()
        self.config_label.setObjectName('secondary')
        footer.addWidget(self.config_label,1)
        footer.addStretch(1)
        self.make_button(footer,'事件与诊断',self.open_event_details,'查看出口事件、人员状态和诊断记录')
        menu=self.make_menu(footer,'导出','保存场景、结果包或对照报告')
        self.export_menu=menu
        menu.addAction('保存场景',self.save_scene)
        self.export_button=menu.addAction('导出结果包',self.export)
        self.export_replay_action=menu.addAction('导出结果包（带回放轨迹）',self.export_replay)
        self.export_comparison_action=menu.addAction('导出对照回放包',self.export_pair_replay)
        self.result_only_action=menu.addAction('导出结果包（仅结果）',self.export_result_only)
        self.report_action=menu.addAction('导出对照报告',self.export_report)
        self.save_as_button=menu.addAction('另存结果到其他目录',self.export)
        self.retry_button=menu.addAction('重试保存',self.retry_save)
        layout.addWidget(self.monitor_footer)
        self.event_details=()
        return monitor

    def build_results(self):
        self.tabs=QTabWidget()
        pg.setConfigOption('foreground','#475569')
        self.plot=pg.PlotWidget(background='w',axisItems={'left':PeopleAxis(orientation='left'),
                                                        'bottom':ChartAxis(orientation='bottom')})
        self.plot.setMinimumHeight(240)
        self.plot.setLabel('bottom','仿真时间（秒）')
        self.plot.setLabel('left','离场人数（人）')
        self.plot.setLimits(xMin=0,yMin=0,minXRange=1,minYRange=1)
        self.plot.setMouseEnabled(x=False,y=False)
        self.plot.setMenuEnabled(False)
        self.plot.hideButtons()
        self.plot.getPlotItem().layout.setContentsMargins(2,7,14,2)
        self.plot.showGrid(x=True,y=True,alpha=.15)
        tick_font=QFont(QApplication.font())
        tick_font.setPixelSize(11)
        for axis in ('left','bottom'):
            self.plot.getAxis(axis).setStyle(tickFont=tick_font,hideOverlappingLabels=False,maxTickLevel=1)
            self.plot.getAxis(axis).enableAutoSIPrefix(False)
        self.plot.getAxis('left').setWidth(56)
        self.curve_legend=self.plot.addLegend(offset=(8,3),verSpacing=0,labelTextSize='12px')
        curve=QWidget()
        curve_layout=QVBoxLayout(curve)
        curve_layout.setContentsMargins(8,4,8,4)
        self.result_position=SingleLineLabel()
        self.result_position.hide()
        curve_layout.addWidget(self.result_position)
        self.curve_summary=QLabel()
        self.curve_summary.setObjectName('curveSummary')
        self.curve_summary.setTextFormat(Qt.TextFormat.PlainText)
        self.curve_summary.setWordWrap(True)
        self.curve_summary.hide()
        curve_layout.addWidget(self.curve_summary)
        curve_layout.addWidget(self.plot,1)
        self.tabs.addTab(curve,'曲线')

        results=QWidget()
        result_layout=QVBoxLayout(results)
        result_layout.setContentsMargins(12,8,12,8)
        self.result_controls=QWidget()
        controls=QHBoxLayout(self.result_controls)
        self.result_control_layout=controls
        self.recent=QComboBox()
        self.recent.setAccessibleName('最近运行')
        self.recent.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.recent.setMinimumContentsLength(12)
        self.recent.addItem('当前运行',None)
        controls.addWidget(QLabel('最近运行'))
        controls.addWidget(self.recent)
        self.group_select=QComboBox()
        self.group_select.setAccessibleName('对照组')
        self.group_select.addItem('选择对照组',None)
        self.group_select.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.group_select.setMaximumWidth(250)
        self.group_select.view().setTextElideMode(Qt.TextElideMode.ElideNone)
        controls.addWidget(self.group_select)
        self.pair_select=QComboBox()
        self.pair_select.setAccessibleName('切换对照策略')
        self.pair_select.setPlaceholderText('切换 A / B 策略')
        self.pair_select.setToolTip('在同一回看时刻切换对照策略')
        controls.addWidget(self.pair_select)
        controls.addStretch(1)
        result_layout.addWidget(self.result_controls)
        self.result_layout=result_layout
        self.pair_info=SingleLineLabel()
        self.pair_info.setObjectName('secondary')
        result_layout.addWidget(self.pair_info)
        self.stats=ResultsTable(0,7)
        self.stats.setHorizontalHeaderLabels(['策略','终态','完成率','剩余（人）','T95（秒）','T100（秒）','主动改道均值（次）'])
        self.configure_table(self.stats)
        header=self.stats.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setMinimumSectionSize(88)
        self.stats.cellClicked.connect(self.review_result_row)
        result_layout.addWidget(self.stats,1)
        self.tabs.addTab(results,'结果表')

        diagnostics=QWidget()
        pane=QVBoxLayout(diagnostics)
        pane.setContentsMargins(12,8,12,8)
        self.diag_type=QComboBox()
        self.diag_type.setAccessibleName('诊断表')
        for key,label in DIAGNOSTIC_TABLES.items():
            self.diag_type.addItem(label,key)
        self.diag_type.addItem('运行事件与人员','run_events')
        pane.addWidget(self.diag_type,alignment=Qt.AlignmentFlag.AlignLeft)
        self.diag_info=SingleLineLabel()
        self.diag_info.setObjectName('secondary')
        pane.addWidget(self.diag_info)
        diag_split=QSplitter(Qt.Orientation.Horizontal)
        self.diag_split=diag_split
        pane.addWidget(diag_split,1)
        self.diag_plot=pg.PlotWidget(background='w',axisItems={'left':PeopleAxis(orientation='left')})
        self.diag_plot.addLegend()
        diag_split.addWidget(self.diag_plot)
        self.diag_empty=QLabel()
        self.diag_empty.setObjectName('secondary')
        self.diag_empty.setWordWrap(True)
        self.diag_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pane.addWidget(self.diag_empty,1)
        self.diag_table=QTableWidget()
        self.configure_table(self.diag_table)
        diag_split.addWidget(self.diag_table)
        diag_split.setSizes([500,850])
        self.tabs.addTab(diagnostics,'诊断')
        self.diag_dir=None
        self.diag_type.currentIndexChanged.connect(self.show_diagnostics)
        return self.tabs

    def set_compact_controls(self,compact):
        for label in self.parameter_labels:
            label.setVisible(not compact)
        self.workbench_title.setText('SafeFlow' if compact else 'SafeFlow 全景疏散工作台')
        self.legend_title.setVisible(not compact)
        self.exit_overview.setVisible(not compact or bool(self.exit_overview.events))
        self.replay_divider.setVisible(not compact)
        target=self.compact_navigation_layout if compact else self.result_layout
        target.insertWidget(0,self.result_controls,1 if compact else 0)
        self.result_controls.show()
        selectors=self.result_control_layout if compact else self.map_heading
        selectors.insertWidget(3 if compact else 1,self.pair_select)
        self.pair_select.setVisible(len(self.cohort())==2)
        self.compact_navigation.setVisible(compact)
        self.monitor_footer.setVisible(not compact)
        self.event_label.setVisible(not compact)
        self.result_position.setVisible(compact)
        self.update_summary_visibility()

    def style_workbench(self):
        apply_light_theme(self)
        self.setStyleSheet(self.styleSheet()+'''
            QLabel#workbenchTitle,QLabel#sectionTitle{font-size:15px;font-weight:700;}
            QLabel#curveSummary{background:#e9f0fa;color:#173c72;border-radius:4px;padding:4px 8px;font-weight:600;}
            QLabel#secondary,QFrame#statusStrip QLabel{font-size:12px;color:#475569;}
            QFrame#surface{background:#fff;border:1px solid #d8e3f0;border-radius:8px;}
            QFrame#metricCard{background:#edf4ff;border:1px solid #d6e5fb;border-radius:6px;}
            QLabel#metricValue{font-size:20px;font-weight:700;color:#17458c;}
            QLabel#metricTime{font-size:15px;font-weight:700;color:#17458c;}
            QLabel#stageBadge{background:#dbeafe;color:#173c72;border-radius:5px;padding:2px 6px;font-weight:600;}
            QFrame#statusStrip{background:#e9f0fa;border-radius:5px;}
            QLabel#densityLegend{color:#17243b;font-size:12px;padding:2px 6px;
                background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #999dff,stop:.34 #99ffed,
                                           stop:.67 #ceff99,stop:1 #ff9999);}
            QPushButton,QToolButton{padding:0 14px;}
            QToolButton{background:white;border:1px solid #bac7d8;border-radius:5px;padding:0 10px 0 8px;}
            QToolButton::menu-indicator{subcontrol-origin:padding;subcontrol-position:right center;right:5px;}
            QComboBox{padding:0 24px 0 8px;min-height:28px;}
            QWidget#runSettings QComboBox{padding-right:8px;}
            QCheckBox{spacing:6px;padding:2px;}
            QCheckBox::indicator{width:13px;height:13px;background:#fff;border:1px solid #64748b;border-radius:3px;}
            QCheckBox::indicator:checked{background:#2459b6;border-color:#2459b6;}
            QCheckBox::indicator:disabled{background:#e9eef5;border-color:#94a3b8;}
            QCheckBox::indicator:checked:disabled{background:#64748b;border-color:#64748b;}
            QTabBar::tab{min-height:28px;padding:0 16px;}
            QHeaderView::section{padding:0 5px;}
            QPushButton#primaryButton:enabled{background:#2459b6;color:#fff;border:2px solid #2459b6;font-weight:600;}
            QPushButton#primaryButton:hover{background:#1e4c9c;}
            QPushButton#primaryButton:focus{border-color:#102d61;}
            QPushButton:focus,QToolButton:focus,QComboBox:focus{border:1px solid #2459b6;}
            QProgressBar{background:#e8eef7;border:0;border-radius:4px;text-align:center;color:#16345d;}
            QProgressBar::chunk{background:#9bc5fd;border-radius:4px;}
        ''')

    def make_button(self,line,text,callback,tooltip):
        button=QPushButton(text)
        button.setFixedHeight(32)
        button.setMaximumWidth(160)
        button.setSizePolicy(QSizePolicy.Policy.Fixed,QSizePolicy.Policy.Fixed)
        button.clicked.connect(callback)
        button.setToolTip(tooltip)
        line.addWidget(button)
        return button

    def make_menu(self,line,text,tooltip):
        button=QToolButton()
        button.setText(text)
        button.setFixedHeight(32)
        button.setToolTip(tooltip)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu=QMenu(button)
        menu.setToolTipsVisible(True)
        button.setMenu(menu)
        line.addWidget(button)
        return menu

    @staticmethod
    def configure_table(table):
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(28)
        table.horizontalHeader().setFixedHeight(32)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setVerticalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)

    def select_scene(self):
        if self.scenes.currentIndex()<0:
            return
        self.custom=None
        self.config_path=DEFAULT_CONFIG
        self.config_source='预设配置'
        # The one-person verification preset defaults to the reference policy.
        if self.scene_files[self.scenes.currentIndex()]=='single-person.json':
            with QSignalBlocker(self.policy):
                self.policy.setCurrentIndex(1)
        self.settings_changed()

    def restore_config(self):
        if self.pair_input or self.history_id:
            return
        self.config_path=DEFAULT_CONFIG
        self.config_source='预设配置'
        self.settings_changed()

    def scene_path(self):
        if self.custom is not None:
            return self.custom
        return ROOT/'scenarios/continuous'/self.scene_files[self.scenes.currentIndex()]

    def settings_changed(self):
        if self.engaged or self.active_record or self.history_id:
            self.settings_pending=True
            self.update_controls()
            if not self.history_id:
                self.render_status()
        else:
            self.reset()

    def inputs(self, scene_path, config_path, policy):
        scene,config=load_inputs(scene_path,config_path,policy)
        if config.exit_policy!=policy:
            config=configure_policy(scene,config,policy)
        validate(scene,config)
        return scene,config

    def reset(self):
        try:
            inputs=self.inputs(self.scene_path(),self.config_path,POLICIES[self.policy.currentIndex()])
        except (ValueError, OSError, TypeError, KeyError) as exc:
            self.settings_pending=True
            self.status.setText(f'场景或配置无法使用 · {exc}')
            self.update_controls()
            return False
        self.end_comparison()
        self._launch(inputs,self.mode.currentIndex(),self.diagnose.isChecked())
        return True

    def _launch(self,inputs,mode,diagnose,*,preserve_history=False):
        self.retire(recover=True)
        if not preserve_history:
            self.history_id=None
            self.history_pair=None
        self.generation+=1
        scene,config=inputs
        self.active_settings=(scene,config,mode)
        self.active_policy=config.exit_policy
        self.active_record=None
        self.active_pair=None
        self.last_frame=None
        self.play_requested=False
        self.engaged=False
        self.settings_pending=False
        self.setup_note=''
        self.comparison_note=''
        self.times=[];self.counts=[]
        self.last_monitor_time=-1.;self.monitor_open_exits=None
        output=self.output/f'session-{uuid.uuid4().hex}'/'result.json'
        self.worker=PlaybackWorker(output,self.output/'cache') if mode==0 else LiveWorker(output,diagnose)
        self.worker.start()
        self.worker.submit(self.generation,'reset',(scene,config,self.active_policy))
        self.command('speed',float(self.speed.currentText()[:-1]))
        if not self.history_id:
            self.render_view()

    def start_new(self):
        if self.reset():
            self.command('play')

    def reset_current(self):
        if self.history_id or self.pair_input:
            return
        if self.engaged and not self.active_record:
            description=('停止现场重算，保存当前的部分结果，然后返回待运行状态。'
                         if isinstance(self.worker,LiveWorker) else '停止本次回放并返回待运行状态。')
            if QMessageBox.question(self,'重置本次运行',description,
                                    QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:
                return
        self.reset()

    def primary_action(self):
        if self.pause_button.isEnabled():
            self.pause_button.click()
        elif self.primary.isEnabled():
            self.primary.click()

    def start_closure_demo(self):
        if self.history_id or self.pair_input or CLOSURE_SCENE not in self.scene_files:
            return
        with QSignalBlocker(self.scenes), QSignalBlocker(self.mode), QSignalBlocker(self.policy):
            self.scenes.setCurrentIndex(self.scene_files.index(CLOSURE_SCENE))
            self.mode.setCurrentIndex(0)
            self.policy.setCurrentIndex(1)
        self.custom=None
        self.config_path=DEFAULT_CONFIG
        self.config_source='预设配置'
        self.speed.setCurrentText('2×')
        self.start_comparison()

    def start_comparison(self):
        if self.pair_input or self.history_id:
            return
        try:
            scene,config=self.inputs(self.scene_path(),self.config_path,'B-v2')
            a=(scene,configure_policy(scene,config,'nearest'))
            mode=self.mode.currentIndex()
            diagnose=self.diagnose.isChecked()
        except (ValueError,OSError,TypeError,KeyError) as exc:
            self.status.setText(f'无法开始 A / B-v2 对照 · {exc}')
            return
        self.pair_input=((scene,config),mode,diagnose)
        self.pair_first=None
        with QSignalBlocker(self.policy):
            self.policy.setCurrentIndex(POLICIES.index('nearest'))
        self._launch(a,mode,diagnose)
        self.command('play')

    def end_comparison(self):
        self.pair_input=None
        self.pair_first=None

    def retire(self,*,recover=False):
        if self.worker is None:
            return
        waiting=recover and self.engaged and isinstance(self.worker,LiveWorker) and self.active_record is None
        self.worker.submit(self.generation,'close')
        self.retiring[self.worker]=(self.active_settings[2],waiting)
        self.cancel_wait+=int(waiting)
        self.worker=None

    def command(self,action,payload=None,*,background=False):
        if self.history_id and action!='speed' and not background:
            return
        if action=='play' and (self.worker is None or self.active_record or
                               self.last_frame and self.last_frame.error or self.settings_pending and not self.engaged):
            if not self.reset():
                return
        if not self.worker:
            return
        if action in ('play','step'):
            self.engaged=True
            self.setup_note=''
        if action in ('play','pause','step','seek'):
            self.play_requested=action=='play'
        self.worker.submit(self.generation,action,payload)
        self.update_controls()

    def cancel(self):
        if self.history_id or not self.worker or self.active_record:
            return
        self.retire(recover=True)
        self.end_comparison()
        self.play_requested=False
        self.stage.setText('取消中' if self.cancel_wait else '已取消')
        self.status.setText('正在保存部分结果…' if self.cancel_wait else '已取消回放')
        self.disable_replay_controls()
        self.update_controls()

    def disable_replay_controls(self):
        self.timeline.setEnabled(False)
        self.timeline.set_events(())
        self.end_button.hide()

    @staticmethod
    def latest_frame(worker):
        latest=None
        while True:
            try:
                latest=worker.frames.get_nowait()
            except queue.Empty:
                return latest

    def poll(self):
        self.poll_file_job()
        for worker,(mode,waiting) in tuple(self.retiring.items()):
            ended=not worker.is_alive()
            frame=self.latest_frame(worker)
            if frame and frame.result:
                record=self.capture_run(frame,worker,mode)
                if waiting and not self.worker and not self.history_id:
                    self.active_record=record
                    self.last_frame=frame
                    self.render_view()
                elif self.visible_record() is record:
                    self.use_diagnostics(record.diagnostics)
                    self.render_status()
                elif frame.save_error or frame.diagnostics_error:
                    self.status.setText(f'{record.result.scenario.name} · 部分结果保存失败，可在最近运行中另存')
            if ended:
                self.finish_retired_save(worker.output)
                del self.retiring[worker]
                self.cancel_wait-=int(waiting)
                if waiting and not self.history_id:
                    if not self.worker and not self.active_record:
                        self.stage.setText('已取消')
                        self.status.setText('计算已停止，部分结果未能回收')
                    elif not self.last_frame or not self.last_frame.error:
                        self.render_status()
                self.update_controls()
        if self.closing:
            if not self.retiring and not self.close_prompt_open:
                self.poller.stop()
                if self.confirm_unsaved():
                    self.close_approved=True
                    self.close()
                else:
                    self.closing=False
                    self.discard_on_close.clear()
                    self.centralWidget().setEnabled(True)
                    self.render_view()
                    self.poller.start()
            return
        if not self.worker:
            return
        frame=self.latest_frame(self.worker)
        if frame is None or frame.generation!=self.generation:
            return
        self.last_frame=frame
        if frame.error:
            self.end_comparison()
            self.play_requested=False
        if frame.result:
            prior=self.active_record
            self.active_record=self.capture_run(frame,self.worker,self.active_settings[2])
            self.play_requested=False
            if not self.history_id and prior is None:
                self.show_results()
            if self.visible_record() is self.active_record:
                self.use_diagnostics(self.active_record.diagnostics)
            if not frame.saving:
                self.advance_comparison(self.active_record)
        if frame.generation==self.generation and not self.history_id:
            time_s=self.pair_times.get(self.pair_key(self.cohort()))
            if frame.result and time_s is not None:
                self.show_record(self.active_record,time_s)
            else:
                self.render_frame(frame)
        self.update_controls()

    def finish_retired_save(self,path):
        for record in self.records.values():
            if not record.saving or record.path!=path:
                continue
            record.saving=False
            try:
                written=path.is_file()
            except OSError:
                written=False
            if record.saved_copy and not written:
                record.path=record.saved_copy
            elif not written:
                record.save_error='保存进程提前结束'
            return

    def capture_run(self,frame,worker,mode):
        result=frame.result
        record=self.records.get(result.run_id)
        if record is None:
            record=RunRecord(result,MODES[mode],worker.output)
            self.records[result.run_id]=record
            self.add_recent(record)
            if isinstance(worker,PlaybackWorker):
                record.recorded_run_id=worker.recorded_run_id
                self.keep_trace(record,worker.trace)
        record.saving=frame.saving
        record.save_error=frame.save_error
        if record.save_error and record.saved_copy:
            record.path=record.saved_copy
            record.save_error=''
        record.diagnostics_error=frame.diagnostics_error
        record.diagnostics=frame.diagnostic_path or record.diagnostics
        record.final_opened=frame.open_exits
        return record

    def keep_trace(self,record,trace):
        record.trajectory=trace
        record.has_trajectory=True
        record.trace_checked=True
        record.trajectory_error=''
        run_id=record.result.run_id
        if run_id in self.trace_order:
            self.trace_order.remove(run_id)
        self.trace_order.append(run_id)
        if len(self.trace_order)>3:
            oldest=self.records[self.trace_order.pop(0)]
            oldest.trajectory=None
            oldest.trace_checked=False

    def advance_comparison(self,record):
        if self.pair_input is None:
            return
        if self.pair_first is None:
            if record.result.status in ('cancelled','error'):
                self.end_comparison()
                return
            self.pair_first=record
            with QSignalBlocker(self.policy):
                self.policy.setCurrentIndex(POLICIES.index('B-v2'))
            self._launch(*self.pair_input,preserve_history=True)
            self.command('play',background=True)
        else:
            self.active_pair,note=self.register_pair(self.pair_first,record)
            if not self.history_id:
                self.comparison_note=note
            self.end_comparison()
            self.show_results()
            if self.history_id and self.map.snapshot:
                self.cursor.setValue(self.map.snapshot.time_s)

    def visible_record(self):
        return self.records.get(self.history_id) if self.history_id else self.active_record

    def cohort(self):
        selected=self.visible_record()
        if selected:
            key=self.history_pair if self.history_id else self.active_pair
            return self.pairs.get(key,(selected,))
        return (self.pair_first,) if self.pair_first else ()

    @staticmethod
    def pair_key(cohort):
        if len(cohort)==2:
            return tuple(sorted(record.result.run_id for record in cohort))

    def register_pair(self,first,second):
        issues=comparison_issues((first.result,second.result))
        if issues:
            return None,'无法对照 · '+'、'.join(issues)
        key=self.pair_key((first,second))
        if key not in self.pairs:
            order={'nearest':0,'B-v1':1,'B-v2':2}
            pair=tuple(sorted((first,second),key=lambda record:(
                order.get(record.result.config.exit_policy,3),record.result.config.exit_policy)))
            self.pairs[key]=pair
            try:
                timestamp=second.path.stat().st_mtime
            except OSError:
                timestamp=time.time()
            self.group_recorded_times[key]=datetime.fromtimestamp(timestamp).strftime('%m-%d %H:%M:%S')
            self.group_select.addItem('',key)
            self.update_group_labels()
        return key,''

    def bookmark_text(self,run_id,time_s):
        if run_id is None:
            return f'共同保存 {time_s:.2f} 秒'
        strategy=policy_name(self.records[run_id].result.config.exit_policy).split(' · ')[0]
        return f'{strategy} 保存 {time_s:.2f} 秒'

    def update_bookmark_control(self):
        key=self.pair_key(self.cohort())
        bookmarks=self.pair_bookmarks.get(key,{})
        visible=None in bookmarks or len(set(bookmarks.values()))>1
        self.bookmark_button.setVisible(visible)
        self.bookmark_button.setEnabled(bool(self.visible_record() and self.visible_record().trajectory))
        if visible:
            current=self.pair_times.get(key)
            picked=next((self.bookmark_text(run_id,value) for run_id,value in bookmarks.items() if value==current),None)
            self.bookmark_button.setText(picked or '保存时刻')
            self.bookmark_button.setToolTip('选择对照起点 · '+' / '.join(
                self.bookmark_text(run_id,value) for run_id,value in bookmarks.items()))

    def build_bookmark_menu(self):
        self.bookmark_menu.clear()
        key=self.pair_key(self.cohort())
        for run_id,value in self.pair_bookmarks.get(key,{}).items():
            action=self.bookmark_menu.addAction(self.bookmark_text(run_id,value))
            action.triggered.connect(lambda checked=False,time_s=value:self.seek(time_s))

    def update_group_labels(self):
        names={key:pair[0].result.scenario.name for key,pair in self.pairs.items()}
        scene_counts=Counter(names.values())
        labels={}
        for key,pair in self.pairs.items():
            strategies=' / '.join(policy_name(record.result.config.exit_policy).split(' · ')[0] for record in pair)
            label=f'{names[key]} · {strategies}'
            if scene_counts[names[key]]>1:
                label+=f' · {self.group_recorded_times[key]}'
            labels[key]=label
        repeated=Counter(labels.values())
        for index in range(1,self.group_select.count()):
            key=self.group_select.itemData(index)
            label=labels[key]
            ids=' / '.join(run_id[:6] for run_id in key)
            self.group_select.setItemText(index,f'{label} · {ids}' if repeated[label]>1 else label)
            self.group_select.setItemData(index,f'{label} · {ids}',Qt.ItemDataRole.ToolTipRole)
        metrics=self.group_select.fontMetrics()
        width=max(metrics.horizontalAdvance(self.group_select.itemText(i)) for i in range(self.group_select.count()))
        self.group_select.view().setMinimumWidth(min(width+44,self.screen().availableGeometry().width()))

    def add_recent(self,record):
        r=record.result
        self.recent.insertItem(1,f'{r.scenario.name} · {policy_name(r.config.exit_policy)} · {record.source} · {r.run_id[:6]}',r.run_id)

    def select_recent(self,index):
        self.select_result(self.recent.itemData(index))

    def select_result(self,run_id):
        if run_id is None:
            self.return_to_run()
            return
        pair_key=self.pair_key(self.cohort())
        if pair_key and run_id in pair_key:
            if self.map.snapshot:
                self.pair_times.setdefault(pair_key,self.map.snapshot.time_s)
        else:
            matches=[key for key in self.pairs if run_id in key]
            pair_key=matches[0] if len(matches)==1 else None
        self.history_id=run_id
        self.history_pair=pair_key
        self.comparison_note=''
        self.render_view()

    def select_group(self,index):
        key=self.group_select.itemData(index)
        current=self.visible_record()
        if key is None:
            if not self.history_id:
                self.history_id=current.result.run_id if current else None
        elif not current or current.result.run_id not in key:
            self.history_id=self.pairs[key][-1].result.run_id
        else:
            self.history_id=current.result.run_id
        self.history_pair=key
        self.comparison_note=''
        self.render_view()

    def return_to_run(self):
        self.history_id=None
        self.history_pair=None
        self.comparison_note=''
        self.render_view()

    def update_controls(self):
        history=bool(self.history_id)
        self.settings_bar.setVisible(not history)
        self.history_bar.setVisible(history)
        record=self.visible_record()
        frame=self.last_frame
        can_resume=self.engaged and self.worker is not None and not self.active_record and not (frame and frame.error)
        if self.play_requested:
            primary='继续'
        elif self.settings_pending and not can_resume:
            primary='按新设置运行'
        elif self.active_record or frame and frame.error or self.engaged and not self.worker:
            primary='重新运行'
        else:
            primary='继续' if self.engaged else '开始仿真'
        self.primary.setText(primary)
        self.primary.setEnabled(not history and not self.play_requested and bool(self.worker or self.active_record or self.engaged)
                                and not (self.pair_input and self.active_record and self.active_record.saving))
        self.pause_button.setEnabled(not history and self.play_requested)
        self.step_button.setEnabled(not history and self.engaged and bool(self.worker and frame and frame.snapshot and not self.play_requested
                                                         and not self.active_record and not frame.preparing and not frame.error))
        self.cancel_button.setEnabled(not history and bool(self.worker and self.engaged and not self.active_record))
        self.new_button.setVisible(not history and self.settings_pending and can_resume and not self.pair_input)
        self.new_button.setToolTip('应用上方设置。正在进行的现场重算会回收部分结果。')
        unlocked=not self.pair_input
        for control in (self.scenes,self.policy,self.mode):
            control.setEnabled(unlocked)
        self.pair_button.setVisible(not history)
        self.pair_button.setEnabled(unlocked and not history)
        self.demo_button.setEnabled(unlocked and not history and CLOSURE_SCENE in self.scene_files)
        self.reset_action.setEnabled(unlocked and not history and self.engaged)
        configure_diagnostics=not history and self.mode.currentIndex()==1
        self.diagnose.setVisible(configure_diagnostics)
        self.diagnose.setEnabled(unlocked and configure_diagnostics)
        self.history_new.setEnabled(unlocked)
        self.config_label.setText(self.config_source)
        self.config_label.setVisible(self.config_source!='预设配置' and not history)
        self.config_label.setToolTip({
            '预设配置':'随所选场景和策略选用内置配置',
            '历史配置':'沿用历史结果中的配置',
            '导入配置':str(self.config_path),
        }[self.config_source])
        self.restore_config_action.setEnabled(unlocked and not history and self.config_source!='预设配置')
        save_failed=bool(record and record.save_error)
        export_blocker=self.full_export_blocker(record)
        files_idle=self.file_job is None
        self.open_result_action.setEnabled(files_idle)
        self.export_button.setEnabled(files_idle and record is not None and not export_blocker)
        self.export_button.setToolTip(export_blocker or '导出结果及已关联的诊断')
        self.export_button.setVisible(not save_failed)
        can_export_replay=bool(record and record.has_trajectory)
        self.export_replay_action.setEnabled(files_idle and can_export_replay and not export_blocker)
        self.export_replay_action.setToolTip(export_blocker or (
            '携带完整轨迹和当前回看时刻' if can_export_replay else '此结果没有可用的时间轴轨迹'))
        self.result_only_action.setEnabled(files_idle and record is not None)
        cohort=self.cohort()
        pair_ready=len(cohort)==2 and all(entry.has_trajectory for entry in cohort)
        self.export_comparison_action.setEnabled(files_idle and pair_ready and not any(self.full_export_blocker(entry) for entry in cohort))
        self.update_bookmark_control()
        self.demo_launch.setVisible(not history and len(cohort)<2)
        with QSignalBlocker(self.group_select):
            key=self.pair_key(cohort)
            index=next((i for i in range(1,self.group_select.count()) if self.group_select.itemData(i)==key),0)
            self.group_select.setCurrentIndex(index)
            self.group_select.setToolTip(self.group_select.itemData(index,Qt.ItemDataRole.ToolTipRole) or '选择要查看的对照组')
        self.group_select.setVisible(bool(self.pairs))
        self.report_action.setEnabled(len(cohort)==2)
        self.save_as_button.setVisible(save_failed)
        self.save_as_button.setEnabled(files_idle and not export_blocker)
        self.save_as_button.setToolTip(export_blocker)
        self.retry_button.setVisible(save_failed or self.failed_save is not None)
        self.retry_button.setEnabled(files_idle)
        self.pair_select.setVisible(len(cohort)==2)
        if len(cohort)==2:
            with QSignalBlocker(self.pair_select):
                ids=[entry.result.run_id for entry in cohort]
                if [self.pair_select.itemData(i) for i in range(self.pair_select.count())]!=ids:
                    self.pair_select.clear()
                    for entry in cohort:
                        self.pair_select.addItem(policy_name(entry.result.config.exit_policy),entry.result.run_id)
                self.pair_select.setCurrentIndex(self.pair_select.findData(record.result.run_id))
        if history:
            policy=record.result.config.exit_policy
            caption=f'{record.result.scenario.name} · {policy_name(policy)} · {record.source}'
            if policy not in POLICIES:
                caption+=' · 历史策略仅供查看，新建使用 A'
            path=record.opened_path or record.path
            file_name=f'{path.parent.name}/{path.name}' if path.name=='result.json' else path.name
            self.history_label.setText(f'{caption} · 文件 {file_name}')
            self.history_label.setToolTip(f'{caption}\n当前文件 · {path}')
        with QSignalBlocker(self.recent):
            self.recent.setCurrentIndex(self.recent.findData(self.history_id) if history else 0)

    @staticmethod
    def fill_row(table,row,values,*,numbers_from=None):
        for col,value in enumerate(values):
            text='未达到' if value is None else str(value)
            item=table.item(row,col)
            if item is None:
                item=QTableWidgetItem(text)
                if numbers_from is not None and col>=numbers_from:
                    font=QFont('Consolas')
                    font.setStyleHint(QFont.StyleHint.Monospace)
                    font.setPixelSize(13)
                    item.setFont(font)
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter)
                table.setItem(row,col,item)
            elif item.text()!=text:
                item.setText(text)

    def toggle_heat(self,enabled):
        self.map.heat=enabled
        self.density_legend.setVisible(enabled)
        self.map.update()

    def set_map(self,scene,snapshot,opened):
        if self.map.data!=scene:
            self.map.prepareGeometryChange()
            self.map.data=scene
            self.map_area.scene_aspect=scene.width_m/scene.height_m
            self.view.fit_scene()
            self.map_area.fit_timer.start(0)
            self.map_caption.setText(f'{scene.name} · {scene.width_m:g} × {scene.height_m:g} 米 · {len(scene.agents)} 人')
            self.update_map_legend(scene)
        self.map.snapshot,self.map.opened=snapshot,opened
        self.map.update()

    def update_map_legend(self,scene):
        colors=exit_colors(scene)
        names=exit_display_names(scene)
        entries=[('●',f'前往 {names[exit_id]}',color) for exit_id,color in colors.items()]
        visible=[
            (symbol,self.map_legend.fontMetrics().elidedText(label,Qt.TextElideMode.ElideRight,86),color)
            for symbol,label,color in entries[:6]
        ]
        if len(entries)>6:
            visible.append(('','其余见出口表','#475569'))
        visible.extend([
            ('◇','反应等待','#7d5212'),('■','静止','#475569'),('○','未分配','#475569'),
            ('━','开放出口','#475569'),('┄','关闭出口','#ae3038'),
        ])
        def cell(entry):
            symbol,label,color=entry
            return f'<td width="110" height="20"><span style="color:{color}">{symbol}</span> {escape(label)}</td>'
        rows=['<tr>'+''.join(cell(entry) for entry in visible[i:i+2])+'</tr>' for i in range(0,len(visible),2)]
        self.map_legend.setText('<table cellspacing="1">'+''.join(rows)+'</table>')
        self.map_legend.setToolTip(' · '.join(label for _,label,_ in entries))

    def render_view(self):
        self.show_results()
        record=self.visible_record()
        self.use_diagnostics(record.diagnostics if record else None,force=True)
        time_s=self.pair_times.get(self.pair_key(self.cohort()))
        if record and (self.history_id or time_s is not None):
            self.show_record(record,time_s)
        elif self.last_frame:
            self.render_frame(self.last_frame,force=True)
        elif self.active_settings:
            scene,config,_=self.active_settings
            self.set_map(scene,None,tuple(e.exit_id for e in scene.exits))
            self.stage.setText('待运行')
            self.update_monitor(scene,None,self.map.opened)
            self.update_timeline(0,None,scene,())
            self.render_status()
        if not self.history_id and self.engaged and self.worker is None and not self.active_record:
            self.stage.setText('取消中' if self.cancel_wait else '已取消')
            self.status.setText('正在保存部分结果…' if self.cancel_wait else '已取消本次运行')
            self.disable_replay_controls()
        self.update_controls()

    def render_frame(self,frame,*,force=False):
        if frame.error:
            self.stage.setText('运行错误')
            self.status.setText('无法运行 · '+frame.error)
            return
        if frame.scenario and frame.snapshot:
            scene,snap=frame.scenario,frame.snapshot
            self.set_map(scene,snap,frame.open_exits)
            if frame.result:
                stage=TERMINAL_NAMES[frame.result.status]
            elif frame.playing:
                stage='回放中' if frame.duration_s is not None else '计算中'
            else:
                stage=(f'回看第 {snap.time_s:.2f} 秒' if frame.duration_s is not None else '已暂停') if snap.step_index else '待运行'
            self.stage.setText(stage)
            changed=(force or not frame.playing or frame.result or self.monitor_open_exits!=frame.open_exits
                     or time.monotonic()-self.last_monitor_time>=.1)
            if changed:
                record=self.active_record
                self.update_monitor(scene,snap,frame.open_exits,record.result if record else None,
                                    frame.event_log,dt=frame.dt_s,duration=frame.duration_s,
                                    preview=bool(record and not frame.result))
                self.last_monitor_time=time.monotonic()
                self.monitor_open_exits=frame.open_exits
                if self.curve is not None and self.engaged and snap.step_index>0 and (not self.times or snap.time_s>self.times[-1]):
                    first=not self.times
                    if first:
                        self.times.append(0.)
                        self.counts.append(0)
                    self.times.append(snap.time_s)
                    self.counts.append(snap.evacuated_count)
                    self.curve.setData(self.times,self.counts)
                    if first:
                        self.show_curve_data()
                        self.pair_info.setText('运行结束后生成结果')
            self.update_timeline(snap.time_s,frame.duration_s,scene,frame.event_log,frame.dt_s,snap.step_index)
        self.render_status()

    def render_status(self):
        detail=[]
        record=self.visible_record()
        if record:
            r=record.result
            scene,policy=r.scenario,r.config.exit_policy
            text='历史结果' if self.history_id else TERMINAL_NAMES[r.status]
            if self.history_id:
                current_file=record.opened_path or record.path
                detail.append(f'当前文件 · {current_file} · {r.run_id[:8]}')
                if record.replay_error:
                    text+=' · 回放轨迹校验失败'
                    detail.append(record.replay_error)
                elif record.replay_start_s is not None:
                    text+=' · 附带时间轴轨迹'
                elif record.opened_path:
                    text+=' · 未附时间轴轨迹'
                if record.trajectory:
                    if record.trajectory_path:
                        if record.replay_error or record.trajectory_path!=current_file:
                            text+='，当前回放来自本会话先前打开的文件'
                        detail.append(f'当前轨迹来源 · {record.trajectory_path}')
                    elif record.opened_path:
                        text+='，当前回放使用本机匹配轨迹'
                        detail.append('当前轨迹来源 · 本机预设或缓存')
                else:
                    if record.trajectory_error:
                        text+=' · 先前轨迹无法重新读取'
                        detail.append(record.trajectory_error)
                    text+='，可查看终态和曲线'
            if record.saving:
                text+=' · 正在保存部分结果…' if r.status=='cancelled' else ' · 正在保存运行文件…'
            elif record.save_error:
                text+=' · 自动保存失败，结果已保留在内存'
                detail.append(record.save_error)
            elif record.source!='导入结果':
                text+=' · 结果已保存'
            if record.diagnostics_error:
                text+=' · 诊断保存失败'
                detail.append(record.diagnostics_error)
            if self.comparison_note:
                text+=' · '+self.comparison_note
            elif len(self.cohort())==2:
                text+=' · 同输入，可比较'
            if self.full_export_blocker(record):
                text+=' · 可仅导出结果'
        elif self.active_settings:
            scene,_,mode=self.active_settings
            policy=self.active_policy
            text=self.stage.text() if self.engaged else '就绪'
            if mode==0:
                frame=self.last_frame
                if frame and frame.duration_s is not None:
                    if not self.engaged:
                        text+=' · 轨迹已就绪'
                elif frame and frame.calculated_time_s:
                    text+=f' · 正在生成轨迹 {frame.calculated_time_s:.2f} 仿真秒'
                else:
                    text+=' · 正在检查轨迹，开始后可生成缺失轨迹'
            if self.pair_input:
                text+=' · 对照 '+('2/2' if self.pair_first else '1/2')
        else:
            scene=None
            text='请选择场景'
        if self.cancel_wait and not (record and record.saving):
            text+=' · 正在保存部分结果…'
        if self.settings_pending and not self.history_id:
            text+=' · 上方设置待应用'
        if self.setup_note and not self.history_id:
            text+=' · '+self.setup_note
        if scene:
            text+=f' · {scene.name} · {len(scene.agents)} 人 · {scene.width_m:g}×{scene.height_m:g} 米 · 策略 {policy_name(policy)}'
        cohort=self.cohort()
        pair_ready=len(cohort)==2 and all(entry.has_trajectory for entry in cohort)
        action_label='导出对照回放包'
        action_hint='两份对照结果均需有可用的时间轴轨迹'
        snapshot=self.map.snapshot
        if record and pair_ready:
            requested,end=self.pair_replay_times(cohort)
            action_hint='将两份结果、轨迹及同一个回看时刻一起保存'
            if snapshot and requested>end+1e-9:
                strategy=policy_name(policy).split(' · ')[0]
                frame=f'{snapshot.time_s:.2f} 秒'
                if snapshot is r.final_snapshot:
                    frame=f'终态（{frame}）'
                text=f'当前显示 {strategy} {frame}，共同回看最晚为 {end:.2f} 秒 · '+text
                action_label='跳到共同终点并导出'
                action_hint=f'两种策略都将从 {end:.2f} 秒回看'
        self.export_comparison_action.setText(action_label)
        self.export_comparison_action.setToolTip(action_hint)
        self.status.setText(text)
        if detail:
            self.status.setToolTip('\n'.join([text,*detail]))

    def read_record_trace(self,result,path):
        if path is not None:
            portable=load_portable_trajectory(path.parent,result)
            if portable is None:
                raise ValueError('先前打开的文件已无回放轨迹')
            return portable[0]
        return read_local_trajectory(self.output,result)

    def refresh_record_trace(self,record):
        if (self.file_job is not None or self.closing or record.trace_checked or record.trajectory is not None
                or (record.source=='现场重算' and record.trajectory_path is None)):
            return
        record.trace_checked=True
        result,path=record.result,record.trajectory_path

        def completed(trace,error):
            if error:
                record.trajectory_error=str(error)
            elif trace:
                self.keep_trace(record,trace)
            if self.visible_record() is record:
                self.render_view()

        self.start_file_job('恢复回放',lambda progress:self.read_record_trace(result,path),completed)

    def show_record(self,record,time_s=None):
        result=record.result
        self.refresh_record_trace(record)
        final=result.final_snapshot
        if time_s is None:
            time_s=record.replay_start_s
        if record.trajectory and time_s is not None and time_s<final.time_s:
            snap,opened=record.trajectory.snapshot(time_s)
        else:
            snap,opened=final,record.final_opened
        self.set_map(result.scenario,snap,opened)
        self.stage.setText(TERMINAL_NAMES[result.status] if snap is final else f'回看第 {snap.time_s:.2f} 秒')
        self.update_monitor(result.scenario,snap,opened,result,result.event_log,
                            dt=result.config.dt_s,duration=final.time_s,preview=snap is not final)
        self.update_timeline(snap.time_s,final.time_s if record.trajectory else None,
                             result.scenario,result.event_log,result.config.dt_s,snap.step_index)
        self.render_status()

    def update_timeline(self,time_s,duration,scene,records,dt=0.,step=0):
        self.time_label.setText(f'{time_s:.2f} / {duration:.2f} 秒' if duration is not None else f'{time_s:.2f} 秒')
        self.kpis['time'].setText(f'{time_s:.2f}')
        total_steps=round(duration/dt) if duration is not None and dt else '—'
        self.status_progress.setText(f'帧 {step} / {total_steps} · 仿真 {time_s:.2f} 秒')
        if not self.timeline.isSliderDown():
            with QSignalBlocker(self.timeline):
                self.timeline.setRange(0,round(duration*100) if duration else 0)
                self.timeline.setValue(round(time_s*100))
        self.timeline.setEnabled(bool(duration))
        self.end_button.setVisible(bool(duration))
        self.end_button.setEnabled(bool(duration))
        self.cursor.setValue(time_s)
        record=self.visible_record()
        policy=record.result.config.exit_policy if record else self.active_policy
        self.result_position.setText(f'{policy_name(policy)} · 曲线游标 {time_s:.2f} 秒')
        events={r.event_id:r for r in records}
        names=exit_display_names(scene)
        points=[]
        for e in scene.events:
            if duration is not None and e.requested_time_s>duration:
                continue
            reopens=e.action=='open'
            action_label=f'{names[e.exit_id]} {"重开" if reopens else "关闭"}'
            event=events.get(e.event_id)
            actual=event.actual_time_s if event else None
            if actual is None:
                at=e.requested_time_s
                points.append(ReplayEvent(e.event_id,e.exit_id,f'{action_label} · 计划 {at:g} 秒',at,at,reopens))
            else:
                after=min(duration,actual+dt) if duration is not None else actual+dt
                before=actual if duration is None else max(0.,min(actual,duration-dt))
                points.append(ReplayEvent(e.event_id,e.exit_id,f'{action_label} · {actual:.2f} 秒',
                                          actual,after,reopens,before,after,event.status=='applied'))
        points=tuple(sorted(points,key=lambda point:point.time_s))
        self.timeline.set_events(points if duration else ())
        exits=tuple(names.items())
        horizon=max((point.time_s for point in points),default=0.) if duration is None else duration
        self.exit_overview.set_frame(exits,points,time_s,horizon,interactive=bool(duration))
        self.exit_overview.setVisible(not self.content_views.compact or bool(points))

    def jump_to_end(self):
        record=self.visible_record()
        if record:
            self.seek(record.result.final_snapshot.time_s)
        elif self.last_frame and self.last_frame.duration_s is not None:
            self.seek(self.last_frame.duration_s)

    def jump_event(self,index,after=True):
        if 0<=index<len(self.timeline.events):
            event=self.timeline.events[index]
            time_s=event.jump_s if after else event.before_s
            if time_s is not None:
                self.seek(time_s)

    def seek(self,time_s):
        record=self.visible_record()
        if record:
            if record.trajectory:
                key=self.pair_key(self.cohort())
                if key:
                    self.pair_times[key]=time_s
                self.show_record(record,time_s)
                self.update_bookmark_control()
        elif isinstance(self.worker,PlaybackWorker) and self.last_frame and self.last_frame.duration_s is not None:
            self.command('seek',time_s)

    def update_monitor(self,scene,snapshot,opened,result=None,records=(),*,dt=0.,duration=None,preview=False):
        total=len(scene.agents)
        evacuated=snapshot.evacuated_count if snapshot else 0
        remaining=len(snapshot.active_positions) if snapshot else total
        time_s=snapshot.time_s if snapshot else 0.
        self.kpis['out'].setText(f'{evacuated} / {total}')
        self.kpis['remaining'].setText(str(remaining))
        for key in ('t95','t100'):
            label=number(getattr(result.metrics,key+'_s')) if result else (
                '待统计' if snapshot and snapshot.step_index else '待运行')
            self.kpis[key].setText(label)
        progress=round(1000*evacuated/max(1,total))
        self.progress.setValue(min(999,progress) if evacuated<total else progress)
        self.progress.setFormat(f'离场进度  {completion_text(evacuated,total)}')
        assigned=Counter(a.target_exit_id for a in snapshot.active_positions) if snapshot else Counter()
        counts=dict(snapshot.exit_counts) if snapshot else {}
        colors=exit_colors(scene)
        names=exit_display_names(scene)
        self.exit_table.setRowCount(len(scene.exits))
        table=self.exit_table
        overhead=table.horizontalHeader().height()+2*table.frameWidth()
        row_height=table.verticalHeader().defaultSectionSize()
        table.setMinimumHeight(overhead+row_height*min(3,len(scene.exits)))
        table.setMaximumHeight(overhead+row_height*len(scene.exits))
        for row,exit_ in enumerate(scene.exits):
            exit_id=exit_.exit_id
            name=names[exit_id]
            self.fill_row(self.exit_table,row,(name,'开放' if exit_id in opened else '已关闭',
                                              assigned[exit_id],counts.get(exit_id,0)),numbers_from=2)
            item=self.exit_table.item(row,0)
            item.setForeground(QColor(colors[exit_id]))
            item.setToolTip(f'{name} · {DOOR_SIDES[exit_.side]}')
        actual={e.event_id:e for e in records}
        planned={e.event_id:e.requested_time_s for e in scene.events}
        lines=[]
        event_summaries=[]
        if result:
            duration=result.final_snapshot.time_s
        for event in scene.events:
            record=actual.get(event.event_id)
            when=record.actual_time_s if record else None
            # Events are logged at the start of the engine step. The next
            # recorded position frame contains the new exit and assignments.
            observed=(min(duration,when+dt) if duration is not None else when+dt) if when is not None else None
            if observed is not None and time_s+1e-8>=observed:
                note=f'{"已生效" if record.status=="applied" else "状态已满足"} {when:.2f} 秒'
            elif when is not None and time_s+1e-8>=when:
                note=f'实际 {when:.2f} 秒 · 下一帧显示'
            elif (record and record.status=='superseded' and
                  time_s+1e-8>=self.event_step(planned.get(record.superseded_by,event.requested_time_s),dt)):
                note=f'被 {record.superseded_by} 替代'
            elif record and record.status=='failed' and result and not preview:
                note='生效失败'
            elif time_s+1e-8>=event.requested_time_s:
                note='到时未生效' if result and not preview else '等待生效'
            else:
                note='未到计划时刻'
            action='重开' if event.action=='open' else '关闭'
            summary=f'{names[event.exit_id]}{action} · {note}'
            at=event.requested_time_s if when is None else when
            event_summaries.append((at,summary))
            lines.append(f'{summary} · 计划 {event.requested_time_s:g} 秒')
        active={a.agent_id for a in snapshot.active_positions} if snapshot else {a.agent_id for a in scene.agents}
        waiting=sum(a.agent_id in active and a.desired_speed_m_s>0 and time_s<a.reaction_time_s for a in scene.agents)
        stationary=sum(a.agent_id in active and a.desired_speed_m_s==0 for a in scene.agents)
        lines.append(f'反应等待 {waiting} 人 · 静止 {stationary} 人')
        nearest=min(event_summaries,key=lambda entry:(entry[0]>time_s+1e-8,abs(entry[0]-time_s)),default=None)
        self.event_label.setText(nearest[1] if nearest else lines[-1])
        self.event_label.setToolTip('\n'.join(lines))
        notes=[]
        if result and result.agent_summaries:
            forced=sum(a.forced_reselections for a in result.agent_summaries)
            voluntary=sum(a.congestion_switches for a in result.agent_summaries)
            notes.append(f'终态累计  主动改道 {voluntary} 次 · 强制换路 {forced} 次')
        if result:
            mobile=mobile_completion(result)
            if mobile:
                notes.append(f'可移动人员完成率 {completion_text(*mobile)}（{mobile[0]} / {mobile[1]}）')
        self.event_label.setToolTip('\n'.join(lines+notes))
        details=tuple(lines+notes)
        if details!=self.event_details:
            self.event_details=details
            if self.diag_type.currentData()=='run_events':
                self.show_diagnostics()

    @staticmethod
    def event_step(time_s,dt):
        return math.ceil(time_s/dt-1e-8)*dt if dt else time_s

    def show_results(self):
        self.results=[record.result for record in self.cohort()]
        self.plot.clear()
        self.curve_legend.clear()
        self.cursor=pg.InfiniteLine(angle=90,movable=False,pen=pg.mkPen('#6885a8',width=1))
        self.plot.addItem(self.cursor,ignoreBounds=True)
        self.stats.setRowCount(max(1,len(self.results)))
        for row,result in enumerate(self.results):
            m,policy=result.metrics,result.config.exit_policy
            self.fill_row(self.stats,row,(policy_name(policy),TERMINAL_NAMES[result.status],
                                          completion_text(m.evacuated_count,m.initial_count),m.remaining_count,
                                          number(m.t95_s),number(m.t100_s),number(m.mean_congestion_switches)),numbers_from=2)
            item=self.stats.item(row,0)
            item.setForeground(QColor(policy_color(policy)))
            item.setToolTip(f'{result.scenario.name}\n运行 {result.run_id}')
            self.plot.plot([p.time_s for p in result.series],[p.evacuated_count for p in result.series],
                           pen=pg.mkPen(policy_color(policy),width=2),name=self.curve_name(policy))
        if not self.results:
            self.fill_row(self.stats,0,(policy_name(self.active_policy),*('—',)*6),numbers_from=2)
            item=self.stats.item(0,0)
            item.setForeground(QColor(policy_color(self.active_policy)))
            item.setToolTip('')
        self.stats.fit_columns()
        note=self.comparison_note
        if len(self.results)==2:
            note='同输入，可比较 · 点击表格切换策略回看'
            difference=initial_difference(self.results)
            if difference is not None:
                note+=f' · 初始目标不同 {difference} 人'
        summary=comparison_summary(self.results)
        shorter,separator,conclusion=summary.rpartition('  ·  ')
        self.compact_summary.setText(f'{shorter}\n{conclusion}' if separator and '  ·  ' in shorter else summary)
        self.curve_summary.setText(summary)
        self.curve_summary.setVisible(bool(summary))
        self.update_summary_visibility()
        if not note:
            if self.results:
                note='点击表格中的结果回看'
            else:
                note='运行结束后生成结果' if self.engaged else '开始仿真后生成结果'
        self.pair_info.setText(note)
        self.curve=None
        if not self.history_id and self.active_settings and not self.active_record:
            policy=self.active_policy
            self.curve=self.plot.plot(self.times,self.counts,pen=pg.mkPen(policy_color(policy),width=2),name=self.curve_name(policy))
        total=max(1,len(self.active_settings[0].agents)) if self.active_settings else 1
        self.curve_message=pg.TextItem('开始仿真后这里显示离场人数曲线',color='#475569',anchor=(.5,.5))
        font=QFont(QApplication.font())
        font.setPixelSize(12)
        self.curve_message.setFont(font)
        self.curve_message.setPos(30,total/2)
        self.plot.addItem(self.curve_message,ignoreBounds=True)
        if self.results or self.times:
            self.show_curve_data()
        else:
            self.curve_legend.hide()
            self.cursor.hide()
            self.plot.setXRange(0,60,padding=0)
            self.plot.setYRange(0,total,padding=0)

    def update_summary_visibility(self,*_):
        curve_alongside=(not self.content_views.compact and self.details.isChecked()
                         and self.tabs.currentIndex()==CURVE_TAB)
        self.compact_summary.setVisible(bool(self.curve_summary.text()) and not curve_alongside)

    @staticmethod
    def curve_name(policy):
        return '最近出口' if policy=='nearest' else policy_name(policy)

    def show_curve_data(self):
        self.curve_message.hide()
        self.curve_legend.show()
        self.cursor.show()
        self.plot.enableAutoRange()

    def review_result_row(self,row,_column):
        if row>=len(self.results):
            return
        self.select_result(self.results[row].run_id)

    def apply_scene(self,scene,*,policy=None,config=None):
        if self.pair_input:
            raise ValueError('请等待当前 A / B-v2 对照结束')
        if self.closing:
            raise ValueError('连续工作台正在关闭')
        selected=POLICIES[self.policy.currentIndex()] if policy is None else policy
        source=self.config_source if config is None else '预设配置'
        config=self.config_path if config is None else config
        self.inputs(scene,config,selected)
        self.custom,self.config_path=scene,config
        self.config_source=source
        with QSignalBlocker(self.scenes), QSignalBlocker(self.policy):
            self.scenes.setCurrentIndex(-1)
            self.policy.setCurrentIndex(POLICIES.index(selected))
        self.settings_changed()
        if self.history_id:
            self.return_to_run()

    def open_scene(self):
        path,_=QFileDialog.getOpenFileName(self,'连续场景 JSON','','JSON (*.json)')
        if path:
            try:
                self.apply_scene(Path(path))
            except (OSError,ValueError,TypeError,KeyError) as exc:
                QMessageBox.warning(self,'场景未替换',str(exc))

    def import_grid(self):
        path,_=QFileDialog.getOpenFileName(self,'导入已保存的格网场景','','JSON (*.json)')
        if path:
            try:
                self.open_grid_scene(load_scenario(path))
            except (OSError,ValueError,TypeError,KeyError) as exc:
                QMessageBox.warning(self,'导入失败',str(exc))

    def open_grid_scene(self,grid):
        scene=from_grid_scenario(grid)
        self.apply_scene(scene,policy='nearest',config=DEFAULT_CONFIG)
        summary=(f'{scene.name} · {scene.width_m:g} × {scene.height_m:g} 米 · '
                 f'{len(scene.agents)} 人 · {len(scene.exits)} 个出口 · {len(scene.events)} 个事件')
        self.status.setText(('下一次运行 · ' if self.settings_pending else '场景预览 · ')+summary)
        self.raise_()
        self.activateWindow()

    def open_editor(self):
        from .main_window import MainWindow
        editor=MainWindow(open_continuous=self.open_grid_scene)
        editor.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.editors.append(editor)
        editor.destroyed.connect(lambda:self.editors.remove(editor))
        editor.show()

    def open_config(self):
        path,_=QFileDialog.getOpenFileName(self,'连续策略配置','','JSON (*.json)')
        if path and not self.pair_input:
            try:
                self.inputs(self.scene_path(),Path(path),POLICIES[self.policy.currentIndex()])
                self.config_path=Path(path)
                self.config_source='导入配置'
                self.settings_changed()
                if self.history_id:
                    self.return_to_run()
            except (OSError,ValueError,TypeError,KeyError) as exc:
                QMessageBox.warning(self,'配置未替换',str(exc))

    def save_scene(self):
        scene=self.map.data
        if not scene:
            return
        path,_=QFileDialog.getSaveFileName(self,'保存连续场景','continuous-scene.json','JSON (*.json)')
        if path:
            self.save_text('场景',path,dumps(scene))

    def open_result(self):
        if self.file_job is not None:
            return
        path,_=QFileDialog.getOpenFileName(self,'打开历史结果或对照回放包',str(self.output),'JSON (*.json)')
        if path:
            self.begin_history_import(path)

    def start_file_job(self,label,work,completed):
        if self.file_job is not None or self.closing:
            return
        messages=queue.SimpleQueue()
        self.file_job=self.file_executor.submit(work,messages.put),messages,label,completed
        self.file_status.setText(label+'…')
        self.file_status.show()
        self.file_progress.show()
        self.update_controls()

    def poll_file_job(self):
        if self.file_job is None:
            return
        future,messages,label,completed=self.file_job
        while not messages.empty():
            self.file_status.setText(f'{label} · {messages.get_nowait()}…')
        if not future.done():
            return
        self.file_job=None
        self.file_progress.hide()
        self.file_status.hide()
        error=future.exception()
        completed(future.result() if error is None else None,error)
        if self.file_job is None and self.history_id and (record:=self.visible_record()):
            self.refresh_record_trace(record)
        self.update_controls()

    def begin_history_import(self,path):
        known_runs=frozenset(self.records)

        def read(progress):
            progress('读取结果文件')
            return read_history_package(path,self.output,known_runs,progress=progress)

        def completed(data,error):
            try:
                if error is not None:
                    raise error
                self.adopt_history(*data)
            except (OSError,ValueError,TypeError,KeyError,IndexError,OverflowError) as exc:
                self.status.setText('无法打开结果 · '+str(exc))
                QMessageBox.warning(self,'无法打开结果',str(exc))

        self.start_file_job('打开回放',read,completed)

    def load_history(self,path):
        return self.adopt_history(*read_history_package(path,self.output,self.records))

    def adopt_history(self,entries,shared_time):
        for entry in entries:
            result=entry.result
            record=self.records.get(result.run_id)
            if record and record.result.logical_digest!=result.logical_digest:
                raise ValueError('同一运行 ID 对应不同的结果摘要')

        imported=[]
        for entry in entries:
            result=entry.result
            record=self.records.get(result.run_id)
            if record is None:
                record=RunRecord(result,'导入结果',entry.path,final_opened=entry.final_opened,trace_checked=True)
                self.records[result.run_id]=record
                self.add_recent(record)
            record.opened_path=entry.path
            record.replay_start_s=entry.start_time_s
            record.replay_error=entry.replay_error
            if entry.diagnostics is not None:
                record.diagnostics=entry.diagnostics
            if entry.trajectory is not None:
                record.trajectory_path=entry.path if entry.start_time_s is not None else None
                self.keep_trace(record,entry.trajectory)
            imported.append(record)

        self.comparison_note=''
        if shared_time is not None:
            self.history_pair,_=self.register_pair(*imported)
            self.pair_bookmarks[self.history_pair]={None:shared_time}
            self.pair_times[self.history_pair]=shared_time
            record=self.pairs[self.history_pair][0]
        else:
            record=imported[0]
            run_id=record.result.run_id
            previous=self.history_pair
            self.history_pair=None
            if previous and run_id in previous:
                self.history_pair=previous
            elif self.last_import and self.last_import!=run_id:
                self.history_pair,self.comparison_note=self.register_pair(self.records[self.last_import],record)
            elif self.last_import==run_id:
                self.comparison_note='同一运行 · 未重复添加'
            key=self.history_pair
            if key and None not in self.pair_bookmarks.get(key,{}):
                bookmarks=self.pair_bookmarks.setdefault(key,{})
                for item in self.pairs[key]:
                    if item.replay_start_s is not None:
                        bookmarks[item.result.run_id]=item.replay_start_s
                if bookmarks:
                    self.pair_times.setdefault(key,min(bookmarks.values()))
        self.last_import=record.result.run_id
        self.history_id=record.result.run_id
        self.render_view()
        return record

    def new_from_history(self):
        record=self.visible_record()
        if not record or self.pair_input:
            return
        scene,config=record.result.scenario,record.result.config
        note=''
        config_path=config
        config_source='历史配置'
        try:
            if config.exit_policy not in POLICIES:
                raise ValueError('历史研究策略仅供查看')
            validate(scene,config)
        except ValueError:
            try:
                _,config=self.inputs(scene,DEFAULT_CONFIG,'nearest')
            except (ValueError,OSError,TypeError,KeyError) as exc:
                QMessageBox.warning(self,'无法用历史场景新建仿真',str(exc))
                return
            config_path=DEFAULT_CONFIG
            config_source='预设配置'
            note='已用当前模型和 A · 最近出口设置新仿真'
        self.custom,self.config_path=scene,config_path
        self.config_source=config_source
        with QSignalBlocker(self.scenes), QSignalBlocker(self.policy):
            self.scenes.setCurrentIndex(-1)
            self.policy.setCurrentIndex(POLICIES.index(config.exit_policy))
        self.end_comparison()
        self._launch((scene,config),self.mode.currentIndex(),self.diagnose.isChecked())
        self.setup_note=note
        self.render_status()

    def try_save(self,label,writer):
        try:
            path=writer()
        except (OSError,ValueError) as exc:
            self.failed_save=lambda:self.try_save(label,writer)
            self.status.setText(f'{label}保存失败 · {exc}')
        else:
            self.failed_save=None
            self.status.setText(f'{label}已保存 · {path}')
        self.update_controls()

    def save_text(self,label,path,contents):
        def writer():
            atomic_text(path,contents)
            return path
        self.try_save(label,writer)

    def retry_save(self):
        if self.file_job is not None:
            return
        if self.failed_save:
            self.failed_save()
            return
        record=self.visible_record()
        if record and record.save_error:
            try:
                atomic_text(record.path,dumps(record.result))
            except OSError as exc:
                record.save_error=str(exc)
            else:
                record.save_error=''
            self.render_status()
            self.update_controls()

    def export(self):
        self.export_selected()

    def export_replay(self):
        self.export_selected(include_replay=True)

    def export_result_only(self):
        self.export_selected(include_diagnostics=False)

    @staticmethod
    def mark_exported(record,folder):
        record.saved_copy=folder/'result.json'
        if record.save_error:
            record.path=record.saved_copy
            record.save_error=''

    def save_bundle(self,label,writer,commit):
        def completed(path,error):
            if error:
                self.failed_save=lambda:self.save_bundle(label,writer,commit)
                self.status.setText(f'{label}保存失败 · {error}')
            else:
                commit(path)
                self.failed_save=None
                self.status.setText(f'{label}已保存 · {path}')

        self.start_file_job('导出'+label,writer,completed)

    def bundle_input(self,record,include_diagnostics,include_replay):
        result=record.result
        trace,path=record.trajectory,record.trajectory_path
        options=dict(diagnostics=record.diagnostics if include_diagnostics else None,source=record.source,
                     recorded_run_id=record.recorded_run_id,result_only=not include_diagnostics)

        def prepare(progress):
            if include_replay:
                if trace is None:
                    progress('读取已验证的回放轨迹')
                trajectory=trace if trace is not None else self.read_record_trace(result,path)
                if trajectory is None:
                    raise ValueError('此结果没有可用的时间轴轨迹')
                return result,dict(options,trajectory=trajectory)
            return result,options

        return prepare

    @staticmethod
    def full_export_blocker(record):
        if record and record.saving:
            return '运行文件仍在保存。可在「导出」中选择「导出结果包（仅结果）」。'
        if record and record.diagnostics_error and record.diagnostics is None:
            return '诊断保存失败。可仅导出结果，或关联已校验的诊断后再导出。'
        return ''

    def export_selected(self,*,include_diagnostics=True,include_replay=False):
        record=self.visible_record()
        if not record or self.file_job is not None:
            return
        if include_diagnostics and self.full_export_blocker(record):
            self.status.setText(self.full_export_blocker(record))
            return
        start_time_s=None
        if include_replay:
            if not record.has_trajectory:
                self.status.setText('此结果没有可用的时间轴轨迹')
                return
            snapshot=self.map.snapshot
            if snapshot and snapshot.run_id==record.result.run_id:
                start_time_s=snapshot.time_s
        parent=QFileDialog.getExistingDirectory(self,'保存结果包')
        if not parent:
            return
        prepare=self.bundle_input(record,include_diagnostics,include_replay)

        def writer(progress):
            result,options=prepare(progress)
            return export_result(parent,result,**options,start_time_s=start_time_s,progress=progress)

        self.save_bundle('结果包',writer,lambda folder:self.mark_exported(record,folder))

    def pair_replay_times(self,cohort):
        snapshot=self.map.snapshot
        requested=self.pair_times.get(self.pair_key(cohort),snapshot.time_s if snapshot else 0.)
        return requested,comparison_end_time(entry.result for entry in cohort)

    def export_pair_replay(self,*,parent=None):
        cohort=self.cohort()
        if self.file_job is not None or len(cohort)!=2 or not all(record.has_trajectory for record in cohort):
            return
        blocker=next(filter(None,map(self.full_export_blocker,cohort)),'')
        if blocker:
            self.status.setText(blocker)
            return
        requested,end=self.pair_replay_times(cohort)
        if parent is None:
            parent=QFileDialog.getExistingDirectory(self,'保存对照回放包')
        if not parent:
            return
        time_s=min(requested,end)
        if requested>end:
            self.pair_times[self.pair_key(cohort)]=time_s
            self.render_view()
        prepare=tuple(self.bundle_input(record,True,True) for record in cohort)

        def writer(progress):
            return export_comparison_replay(parent,tuple(run(progress) for run in prepare),time_s,progress=progress)

        def commit(folder):
            for record in cohort:
                self.mark_exported(record,folder/f'continuous_{record.result.run_id}_replay')

        self.save_bundle('对照回放包',writer,commit)

    def export_report(self):
        cohort=self.cohort()
        if len(cohort)!=2:
            return
        path,_=QFileDialog.getSaveFileName(self,'连续模型对照报告','continuous-report.html','HTML (*.html)')
        if path:
            results=[record.result for record in cohort]
            sources={record.result.run_id:record.source for record in cohort}
            self.save_text('对照报告',path,report_html(results,sources))

    def open_diagnostics(self):
        path=QFileDialog.getExistingDirectory(self,'打开诊断 CSV 所在目录')
        if not path:
            return
        record=self.visible_record()
        verified=False
        note='尚未选择运行结果'
        if record:
            try:
                checked_diagnostics(path,record.result)
            except (OSError,ValueError,TypeError,KeyError) as exc:
                note=str(exc)
            else:
                verified=True
                record.diagnostics=Path(path)
                record.diagnostics_error=''
        self.use_diagnostics(Path(path),note='' if verified else note,force=True)
        self.update_controls()
        if self.diag_type.currentData()=='run_events':
            self.diag_type.setCurrentIndex(0)
        self.content_views.show_tab(DIAGNOSTICS_TAB)

    def open_event_details(self):
        self.diag_type.setCurrentIndex(self.diag_type.findData('run_events'))
        self.content_views.show_tab(DIAGNOSTICS_TAB)

    def use_diagnostics(self,path,*,note='',force=False):
        if not force and getattr(self,'diagnostic_owner',None)==path:
            return
        self.diagnostic_owner=path
        self.diag_dir=path
        self.diagnostic_note=note
        self.show_diagnostics()

    def show_diagnostics(self,*_):
        self.diag_table.setRowCount(0)
        self.diag_plot.clear()
        name=self.diag_type.currentData()
        self.diag_plot.setVisible(name!='run_events')
        self.set_diagnostic_empty('')
        header=self.diag_table.horizontalHeader()
        header.setStretchLastSection(name=='run_events')
        if name=='run_events':
            self.diag_table.setColumnCount(1)
            self.diag_table.setHorizontalHeaderLabels(['事件与人数统计'])
            self.diag_table.setRowCount(len(self.event_details))
            for row,line in enumerate(self.event_details):
                self.fill_row(self.diag_table,row,(line,))
                self.diag_table.item(row,0).setToolTip(line)
            self.diag_info.setText('出口事件和当前帧的人数统计')
            if not self.event_details:
                self.set_diagnostic_empty('当前没有可查看的出口事件或人数记录。')
            return
        if not self.diag_dir:
            self.diag_info.clear()
            self.set_diagnostic_empty('这次运行没有已关联的诊断记录。\n可以查看「运行事件与人员」，或现场重算并保存完整诊断。')
            return
        p=self.diag_dir/(name+'.csv')
        note=getattr(self,'diagnostic_note','')
        record=self.visible_record()
        scope=f'外部预览 · {note}' if note else (
            f'关联运行 {record.result.run_id[:8]}' if record and record.diagnostics==self.diag_dir else '外部预览')
        try:
            with p.open(encoding='utf-8-sig',newline='') as f:rows=list(csv.reader(f))
            header=rows[0] if rows else [];body=rows[1:];self.diag_table.clear();self.diag_table.setColumnCount(len(header));self.diag_table.setHorizontalHeaderLabels(header);self.diag_table.setRowCount(min(1000,len(body)))
            for i,row in enumerate(body[:1000]):
                for j,value in enumerate(row):self.diag_table.setItem(i,j,QTableWidgetItem(value))
            self.diag_info.setText(f'{scope} · {p.name} · 共 {len(body)} 行，最多预览 1000 行')
            if not body:
                self.set_diagnostic_empty('这张诊断表没有记录。')
                return
            records=[dict(zip(header,row)) for row in body]
            if name=='agent_summary':
                import numpy as np
                counts=[int(r.get('congestion_switches',0)) for r in records]
                if counts:
                    values,edges=np.histogram(counts,bins=np.arange(max(counts)+2)-.5)
                    self.diag_plot.addItem(pg.BarGraphItem(x=(edges[:-1]+edges[1:])/2,height=values,width=.8,brush='#2463eb'))
                self.diag_plot.setLabel('bottom','主动改道次数');self.diag_plot.setLabel('left','人数')
            elif name=='switch_events':
                accepted=[];rejected=[];times=[];a=b=0
                for r in records:
                    if r.get('accepted','').lower() in ('true','1'):a+=1
                    else:b+=1
                    times.append(float(r.get('time_s') or 0));accepted.append(a);rejected.append(b)
                for label,values,color in [('累计接受',accepted,'#2463eb'),('累计拒绝',rejected,'#da6a17')]:
                    self.diag_plot.plot(times,values,pen=pg.mkPen(color,width=2),name=label)
                self.diag_plot.setLabel('bottom','仿真时间',units='s');self.diag_plot.setLabel('left','决策请求次数')
            else:
                field={'assignment_series':'assigned','exit_diagnostics':'departures_last_second','region_diagnostics':'population'}[name]
                group='region' if name=='region_diagnostics' else 'exit_id'
                groups=sorted({r.get(group,'') for r in records})
                names=exit_display_names(record.result.scenario) if group=='exit_id' and record and not note and record.diagnostics==self.diag_dir else {}
                for i,key in enumerate(groups):
                    points=[r for r in records if r.get(group,'')==key and r.get(field) not in ('',None) and r.get('phase','step_end')=='step_end']
                    name=names.get(key,key)
                    self.diag_plot.plot([float(r.get('time_s') or 0) for r in points],[float(r[field]) for r in points],pen=pg.mkPen(pg.intColor(i),width=2),name=name)
                self.diag_plot.setLabel('bottom','仿真时间',units='s');self.diag_plot.setLabel('left',{'assigned':'分配人数','departures_last_second':'近 1 秒离场人数','population':'区域人数'}[field])
        except (OSError, ValueError, IndexError, TypeError) as exc:
            self.diag_info.setText(scope)
            self.set_diagnostic_empty(f'无法读取 {p.name} · {exc}')

    def set_diagnostic_empty(self,text):
        self.diag_split.setVisible(not text)
        self.diag_empty.setText(text)
        self.diag_empty.setVisible(bool(text))

    def closeEvent(self,event):
        if self.close_approved:
            self.file_executor.shutdown(wait=False)
            event.accept()
            return
        event.ignore()
        if self.file_job is not None:
            self.status.setText('结果文件正在处理，完成后即可关闭')
            return
        if self.closing or self.close_prompt_open:
            return
        self.discard_on_close.clear()
        if not self.confirm_unsaved():
            return
        self.closing=True
        self.end_comparison()
        self.play_requested=False
        self.centralWidget().setEnabled(False)
        self.retire(recover=True)
        self.status.setText('正在停止计算并回收运行结果…')

    def confirm_unsaved(self):
        pending=[record for run_id,record in self.records.items()
                 if record.save_error and run_id not in self.discard_on_close]
        if not pending:
            return True
        self.close_prompt_open=True
        try:
            choice=self.unsaved_close_choice(pending)
            if choice=='discard':
                self.discard_on_close.update(record.result.run_id for record in pending)
                return True
            if choice=='save':
                return self.save_unsaved_runs(pending)
            return False
        finally:
            self.close_prompt_open=False

    def unsaved_close_choice(self,pending):
        dialog=QMessageBox(QMessageBox.Icon.Warning,'退出前保存运行结果',
                           f'{len(pending)} 次运行的结果仍在内存中。',parent=self)
        dialog.setInformativeText('可以将这些结果另存到其他目录，或返回工作台。放弃后，未保存的结果会在关闭时丢失。')
        detail='\n'.join(f'{r.result.scenario.name} · {policy_name(r.result.config.exit_policy)} · {r.result.run_id}'
                         for r in pending)
        dialog.setDetailedText(detail)
        save=dialog.addButton('另存',QMessageBox.ButtonRole.AcceptRole)
        stay=dialog.addButton('留在工作台',QMessageBox.ButtonRole.RejectRole)
        discard=dialog.addButton('放弃',QMessageBox.ButtonRole.DestructiveRole)
        dialog.setDefaultButton(stay)
        dialog.setEscapeButton(stay)
        dialog.exec()
        return {save:'save',discard:'discard'}.get(dialog.clickedButton(),'stay')

    def save_unsaved_runs(self,pending):
        parent=QFileDialog.getExistingDirectory(self,'另存未保存的运行结果')
        if not parent:
            return False
        errors=[]
        for record in pending:
            try:
                folder=export_result(parent,record.result,source=record.source,
                                     recorded_run_id=record.recorded_run_id,result_only=True)
            except (OSError,ValueError) as exc:
                errors.append(f'{record.result.scenario.name} · {exc}')
            else:
                record.path=record.saved_copy=folder/'result.json'
                record.save_error=''
        if errors:
            QMessageBox.warning(self,'部分结果仍未保存','\n'.join(errors))
            self.render_view()
        return not errors


def main():
    app=QApplication.instance() or QApplication(sys.argv);app.setApplicationName('SafeFlow');app.setOrganizationName('SmartEvac')
    w=ContinuousWindow();w.show();return app.exec()
