"""Qt workbench for the independently versioned metre-based engine."""
import csv
import queue
import sys
import time
import uuid
from dataclasses import replace
from pathlib import Path
from PySide6.QtCore import Qt, QTimer, QRectF, QPointF, QSignalBlocker
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QMainWindow,QWidget,QVBoxLayout,QHBoxLayout,QPushButton,QLabel,QComboBox,
    QFileDialog,QMessageBox,QGraphicsView,QGraphicsScene,QGraphicsItem,QSplitter,QTabWidget,QTableWidget,
    QTableWidgetItem,QCheckBox,QHeaderView,QApplication,QProgressBar,QFrame,QGridLayout,QScrollArea)
import pyqtgraph as pg
from .continuous_services import asset_root,read_result,report_html,export_result
from .theme import apply_light_theme
from .fonts import ensure_font
from ..storage.files import atomic_text,load_scenario
from ..storage.codec import loads,dumps
from ..continuous.models import from_grid_scenario

ROOT=asset_root()
sys.path.insert(0,str(ROOT/'scripts'))
import demo_support
import demo_playback
import demo_trajectory
demo_support.ROOT=demo_playback.ROOT=demo_trajectory.ROOT=ROOT
from demo_support import DemoWorker,Frame,load_inputs
from demo_playback import PlaybackWorker
from ..continuous import initialize_continuous
from ..continuous.diagnostics import Diagnostics

POLICIES=('B-v2','nearest','B-v1')
TERMINAL_NAMES={'completed':'全部离场','trapped':'无法到达出口','stalled':'停滞','timeout':'超时',
                'cancelled':'已取消','error':'运行错误'}


from desktop_live import LiveWorker


class PhysicalMap(QGraphicsItem):
    def __init__(self):
        super().__init__(); self.data=None; self.snapshot=None; self.opened=(); self.heat=False
    def boundingRect(self):
        return QRectF(-20,-20,self.data.width_m*40+40,self.data.height_m*40+40) if self.data else QRectF()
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
        for e in s.exits:
            color=QColor('#10a383' if e.exit_id in self.opened else '#c43d45');painter.setPen(QPen(color,6))
            if e.side in ('top','bottom'):
                y=0 if e.side=='top' else s.height_m*40
                p1,p2=QPointF(e.start_m*40,y),QPointF(e.end_m*40,y)
            else:
                x=0 if e.side=='left' else s.width_m*40
                p1,p2=QPointF(x,e.start_m*40),QPointF(x,e.end_m*40)
            painter.drawLine(p1,p2);painter.drawText(p1+QPointF(0,-5),e.exit_id)
        colors={e.exit_id:c for e,c in zip(s.exits,['#2463eb','#e28b20','#8b5cf6','#d94569'])}
        people=self.snapshot.active_positions if self.snapshot else s.agents
        reaction={a.agent_id:a.reaction_time_s for a in s.agents}
        now=self.snapshot.time_s if self.snapshot else 0.
        stationary={a.agent_id for a in s.agents if a.desired_speed_m_s==0}
        for a in people:
            radius=a.radius_m*40
            waiting=now < reaction.get(a.agent_id,0.)
            painter.setPen(QPen(QColor('#b56b14' if waiting else 'white'),2.2 if waiting else 1))
            painter.setBrush(QColor('#64748b' if a.agent_id in stationary else '#ffdd8a' if waiting else colors.get(getattr(a,'target_exit_id',None),'#2463eb')))
            painter.drawEllipse(QPointF(a.x_m*40,a.y_m*40),radius,radius)


class PhysicalView(QGraphicsView):
    def resizeEvent(self,event):
        super().resizeEvent(event)
        if not self.sceneRect().isEmpty():self.fitInView(self.sceneRect(),Qt.AspectRatioMode.KeepAspectRatio)


class ContinuousWindow(QMainWindow):
    def __init__(self,output_root=None):
        super().__init__();ensure_font(QApplication.instance())
        self.setWindowTitle('SafeFlow · 全景疏散工作台 R6.2');self.resize(1440,960);self.setMinimumSize(1100,760)
        from PySide6.QtCore import QStandardPaths
        self.output=Path(output_root) if output_root else Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation))/'continuous'
        self.output.mkdir(parents=True,exist_ok=True)
        self.worker=None;self.retiring=[];self.generation=0;self.results=[];self.last_frame=None;self.custom=None;self.editors=[];self.closing=False;self.completed_id=None
        self.times=[];self.counts=[]
        self.pending_cancel=None
        self.pair_input=None;self.active_policy='B-v2';self.play_requested=False
        self.config_path=ROOT/'scenarios/continuous/demo-config.json'
        central=QWidget();self.setCentralWidget(central);layout=QVBoxLayout(central)
        layout.setContentsMargins(18,12,18,12);layout.setSpacing(8)
        mast=QHBoxLayout();titles=QVBoxLayout();titles.setSpacing(2)
        title=QLabel('SafeFlow  /  全景疏散工作台');title.setObjectName('workbenchTitle');titles.addWidget(title)
        titles.addWidget(QLabel('连续模型 0.7.0  ·  最近出口为默认，B-v2 为试验策略'))
        mast.addLayout(titles,1)
        self.make_button(mast,'格网编辑器',self.open_editor)
        self.input_buttons=[self.make_button(mast,'打开连续场景',self.open_scene),self.make_button(mast,'导入格网场景',self.import_grid)]
        layout.addLayout(mast)
        line=QHBoxLayout();self.scenes=QComboBox();self.scenes.addItems(['教室 · 200 人','报告厅 · 300 人','窄通道 · 100 人','联调 · 6 人','单人验证'])
        self.scene_files=['classroom-200.json','auditorium-300.json','bottleneck-100.json','interface-check/scenario.json','single-person.json']
        for label,name in [('反应延迟 · 8 人','desktop-r5/reaction-delay-8.json'),('三出口关闭演示','desktop-r5/three-exit-closure.json')]:
            if (ROOT/'scenarios/continuous'/name).is_file():self.scenes.addItem(label);self.scene_files.append(name)
        for label,name in [('混合人群 · 12 人','mixed-population-12.json'),('静止障碍 · 13 人','mixed-stationary-13.json'),('出口关闭与重开','exit-cycles-12.json')]:
            self.scenes.addItem(label);self.scene_files.append(name)
        self.policy=QComboBox();self.policy.addItems(['B-v2 试验性','A 最近出口（默认）','B-v1 试验性']);self.policy.setCurrentIndex(1)
        self.mode=QComboBox();self.mode.addItems(['流畅回放','实时计算']);self.mode.setCurrentIndex(0)
        self.speed=QComboBox();self.speed.addItems(['0.5×','1×','2×','5×','10×']);self.speed.setCurrentIndex(1)
        for text,control in [('场景',self.scenes),('策略',self.policy),('模式',self.mode),('速度',self.speed)]:line.addWidget(QLabel(text));line.addWidget(control)
        layout.addLayout(line)
        buttons=QHBoxLayout()
        self.make_button(buttons,'开始 / 继续',lambda:self.command('play')).setObjectName('primaryButton')
        self.make_button(buttons,'暂停',lambda:self.command('pause'))
        self.make_button(buttons,'单步',lambda:self.command('step'))
        self.make_button(buttons,'重置',self.reset)
        self.make_button(buttons,'取消',self.cancel)
        self.pair_button=self.make_button(buttons,'A / B-v2 对照',self.start_comparison)
        layout.addLayout(buttons)
        self.status=QLabel('就绪');self.status.setWordWrap(True);self.status.setObjectName('statusStrip');layout.addWidget(self.status)
        workspace=QSplitter(Qt.Orientation.Vertical);layout.addWidget(workspace,1)
        overview=QSplitter(Qt.Orientation.Horizontal);workspace.addWidget(overview)
        map_card=QFrame();map_card.setObjectName('surface');map_layout=QVBoxLayout(map_card);map_layout.setContentsMargins(10,8,10,8)
        map_top=QHBoxLayout();self.map_caption=QLabel('场景动画 · 米制平面');self.map_caption.setObjectName('sectionTitle');map_top.addWidget(self.map_caption,1)
        self.make_button(map_top,'适应窗口',lambda:self.view.fitInView(self.view.sceneRect(),Qt.AspectRatioMode.KeepAspectRatio));map_layout.addLayout(map_top)
        self.view=PhysicalView();self.view.setScene(QGraphicsScene(self));self.map=PhysicalMap();self.view.scene().addItem(self.map)
        self.view.setRenderHint(QPainter.RenderHint.Antialiasing);self.view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.view.setBackgroundBrush(QColor('#e7eef7'));map_layout.addWidget(self.view,1)
        map_layout.addWidget(QLabel('颜色区分目标出口 · 绿线 开放 · 红线 关闭 · 金色 反应等待 · 灰色 静止障碍'))
        overview.addWidget(map_card)
        monitor=QFrame();monitor.setObjectName('surface');monitor_layout=QVBoxLayout(monitor);monitor_layout.setContentsMargins(12,9,12,9)
        heading=QHBoxLayout();name=QLabel('运行监控');name.setObjectName('sectionTitle');heading.addWidget(name,1)
        self.stage=QLabel('就绪');self.stage.setObjectName('stageBadge');heading.addWidget(self.stage);monitor_layout.addLayout(heading)
        numbers=QHBoxLayout();self.kpis={}
        for key,caption in [('time','仿真秒'),('remaining','场内人数'),('out','已离场')]:
            card=QFrame();card.setObjectName('metricCard');vl=QVBoxLayout(card);vl.setContentsMargins(7,6,7,6);vl.setSpacing(1)
            value=QLabel('—');value.setObjectName('metricValue');value.setAlignment(Qt.AlignmentFlag.AlignCenter);vl.addWidget(value)
            label=QLabel(caption);label.setAlignment(Qt.AlignmentFlag.AlignCenter);vl.addWidget(label);numbers.addWidget(card);self.kpis[key]=value
        monitor_layout.addLayout(numbers)
        self.progress=QProgressBar();self.progress.setRange(0,100);self.progress.setFormat('离场进度  %p%');monitor_layout.addWidget(self.progress)
        self.exit_table=QTableWidget(0,4);self.exit_table.setHorizontalHeaderLabels(['出口','状态','分配','离场']);self.exit_table.verticalHeader().hide()
        self.exit_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch);self.exit_table.setMaximumHeight(122);self.exit_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers);monitor_layout.addWidget(self.exit_table)
        self.event_label=QLabel('出口事件：—');self.event_label.setWordWrap(True);monitor_layout.addWidget(self.event_label)
        self.diagnose=QCheckBox('实时计算保存完整诊断');self.heat=QCheckBox('热力图 0—4 人/m²');toggles=QHBoxLayout();toggles.addWidget(self.diagnose);toggles.addWidget(self.heat);monitor_layout.addLayout(toggles)
        files=QGridLayout()
        for i,(label,callback) in enumerate([('打开配置',self.open_config),('保存场景',self.save_scene),('打开历史结果',self.open_result),('导出结果包',self.export),('导出对照报告',self.export_report)]):
            b=QPushButton(label);b.clicked.connect(callback);files.addWidget(b,i//2,i%2)
            if i in (0,2):self.input_buttons.append(b)
        monitor_layout.addLayout(files);monitor_layout.addStretch(1)
        sidebar=QScrollArea();sidebar.setWidgetResizable(True);sidebar.setWidget(monitor);sidebar.setMinimumWidth(320);overview.addWidget(sidebar)
        overview.setStretchFactor(0,1);overview.setStretchFactor(1,0);overview.setSizes([1060,350])
        self.tabs=QTabWidget();workspace.addWidget(self.tabs)
        self.graphs=QWidget();graphs=QVBoxLayout(self.graphs);pg.setConfigOption('foreground','#17243b')
        self.plot=pg.PlotWidget(background='w');self.plot.setLabel('bottom','仿真时间',units='s');self.plot.setLabel('left','离场人数');self.plot.addLegend(offset=(8,3),verSpacing=0);self.plot.setLimits(yMin=0);self.plot.showGrid(x=True,y=True,alpha=.15);graphs.addWidget(self.plot,1)
        self.stats=QTableWidget(0,8);self.stats.setHorizontalHeaderLabels(['模型','策略','终态','完成率','剩余','T95 秒','T100 秒','主动改道均值']);self.stats.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch);graphs.addWidget(self.stats)
        self.stats.setMaximumHeight(106);self.stats.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tabs.addTab(self.graphs,'曲线与结果对照')
        panel=QWidget();pv=QVBoxLayout(panel);actions=QHBoxLayout();self.diag_type=QComboBox();self.diag_type.addItems(['assignment_series','switch_events','agent_summary','exit_diagnostics','region_diagnostics']);actions.addWidget(self.diag_type)
        self.make_button(actions,'打开诊断目录',self.open_diagnostics);pv.addLayout(actions);self.diag_info=QLabel('可查看接受与拒绝决策。仅有结果或回放时，不伪造缺失日志。');pv.addWidget(self.diag_info)
        diag_split=QSplitter(Qt.Orientation.Horizontal);pv.addWidget(diag_split,1)
        self.diag_plot=pg.PlotWidget(background='w');self.diag_plot.addLegend();diag_split.addWidget(self.diag_plot)
        self.diag_table=QTableWidget();diag_split.addWidget(self.diag_table);diag_split.setSizes([500,850]);self.tabs.addTab(panel,'诊断图表与原始表')
        workspace.setSizes([470,265]);workspace.setStretchFactor(0,3);workspace.setStretchFactor(1,2)
        self.diag_dir=None;self.diag_type.currentIndexChanged.connect(self.show_diagnostics)
        apply_light_theme(self)
        self.setStyleSheet(self.styleSheet()+'''
            QLabel#workbenchTitle{font-size:24px;font-weight:700;color:#122747;}
            QLabel#sectionTitle{font-size:15px;font-weight:700;}
            QFrame#surface{background:#fff;border:1px solid #d8e3f0;border-radius:8px;}
            QFrame#metricCard{background:#edf4ff;border:1px solid #d6e5fb;border-radius:6px;}
            QLabel#metricValue{font-size:20px;font-weight:700;color:#17458c;}
            QLabel#stageBadge{background:#dbeafe;color:#173c72;border-radius:5px;padding:4px 9px;font-weight:600;}
            QLabel#statusStrip{background:#e9f0fa;color:#17243b;padding:7px 10px;border-radius:5px;}
            QPushButton#primaryButton{background:#2459b6;color:#fff;border:1px solid #2459b6;font-weight:600;}
            QPushButton#primaryButton:hover{background:#1e4c9c;}
            QProgressBar{background:#e8eef7;border:0;border-radius:4px;text-align:center;color:#16345d;}
            QProgressBar::chunk{background:#9bc5fd;border-radius:4px;}
        ''')
        self.scenes.currentIndexChanged.connect(self.select_scene);self.policy.currentIndexChanged.connect(self.reset);self.mode.currentIndexChanged.connect(self.reset)
        self.diagnose.toggled.connect(self.reset);self.speed.currentIndexChanged.connect(lambda:self.command('speed',float(self.speed.currentText()[:-1])))
        self.heat.toggled.connect(lambda v:(setattr(self.map,'heat',v),self.map.update()))
        self.poller=QTimer(self);self.poller.setTimerType(Qt.TimerType.PreciseTimer)
        self.poller.timeout.connect(self.poll);self.poller.start(16)
        self.reset()

    def make_button(self,line,text,callback):
        b=QPushButton(text);b.clicked.connect(callback);line.addWidget(b);return b
    def select_scene(self,*_):
        self.custom=None
        # This verification input has a different speed and exit width, so its
        # nearest-exit reference must not borrow the demonstration's calibration.
        if self.scenes.currentIndex()==4:
            with QSignalBlocker(self.policy):self.policy.setCurrentIndex(1)
        self.reset()
    def scene_path(self):return self.custom or ROOT/'scenarios/continuous'/self.scene_files[self.scenes.currentIndex()]
    def reset(self,*_):
        self.end_comparison()
        self._launch(self.scene_path(),self.config_path,POLICIES[self.policy.currentIndex()])

    def _launch(self,scene_path,config_path,policy,*,keep_results=False):
        self.retire();self.generation+=1;self.completed_id=None;self.diag_dir=None;self.last_frame=None
        self.active_policy=policy;self.play_requested=False
        if not keep_results:self.results=[]
        self.show_results()
        self.diag_table.setRowCount(0);self.diag_plot.clear()
        self.diag_info.setText('打开诊断目录，或在实时计算中启用完整诊断。')
        self.status.setText('正在校验场景。首次回放需计算轨迹；倍速只影响播放。')
        self.stage.setText('准备中');self.event_label.setText('出口事件：—');self.exit_table.setRowCount(0)
        for value in self.kpis.values():value.setText('—')
        self.progress.setValue(0)
        self.times=[];self.counts=[]
        self.curve=self.plot.plot([],[],pen=pg.mkPen('#da6a17' if keep_results else '#2463eb',width=2),name=policy)
        self.last_monitor_time=-1.
        self.monitor_open_exits=None
        self.curve.setClipToView(True);self.curve.setDownsampling(auto=True,method='peak')
        self.pending_cancel=None
        self.map.prepareGeometryChange();self.map.data=None;self.map.snapshot=None;self.map.update()
        try:
            from ..continuous.codec import scenario_from_dict
            scene=scenario_from_dict(loads(Path(scene_path).read_text(encoding='utf-8-sig')))
            self.map.data=scene;self.map.opened=tuple(e.exit_id for e in scene.exits)
            self.view.setSceneRect(self.map.boundingRect());self.view.fitInView(self.map.boundingRect(),Qt.AspectRatioMode.KeepAspectRatio)
            self.map_caption.setText(f'{scene.name}  /  {scene.width_m:g} × {scene.height_m:g} 米')
            self.kpis['remaining'].setText(str(len(scene.agents)));self.kpis['time'].setText('0.00');self.kpis['out'].setText('0')
            self.map.update()
        except (ValueError,OSError):pass
        out=self.output/f'session-{uuid.uuid4().hex}'/'result.json'
        self.worker=PlaybackWorker(out,self.output/'cache') if self.mode.currentIndex()==0 else LiveWorker(out,self.diagnose.isChecked())
        self.worker.start();self.worker.submit(self.generation,'reset',(scene_path,config_path,policy))
        self.command('speed',float(self.speed.currentText()[:-1]))

    def start_comparison(self):
        try:
            from ..continuous.engine import validate
            scene,config=load_inputs(self.scene_path(),self.config_path,'B-v2')
            validate(scene,config)
            folder=self.output/f'comparison-{uuid.uuid4().hex}'
            inputs=(folder/'scenario.json',folder/'config.json')
            atomic_text(inputs[0],dumps(scene));atomic_text(inputs[1],dumps(config))
        except Exception as exc:
            QMessageBox.warning(self,'无法开始 A / B-v2 对照',str(exc));return
        self.pair_input=inputs;self._comparison_controls(True)
        self._launch(*inputs,'nearest');self.command('play')

    def _comparison_controls(self,locked):
        for widget in (self.scenes,self.policy,self.mode,self.pair_button,*self.input_buttons):widget.setEnabled(not locked)
        self.diagnose.setEnabled(not locked and self.mode.currentIndex()==1)

    def end_comparison(self):
        self.pair_input=None;self._comparison_controls(False)

    def retire(self):
        if self.worker:self.worker.submit(self.generation,'close');self.retiring.append(self.worker);self.worker=None
    def command(self,action,payload=None):
        if action in ('play','step') and (self.worker is None or
                self.last_frame and (self.last_frame.error or self.last_frame.result)):
            self.reset()
        if action in ('play','pause','step'):self.play_requested=action=='play'
        if self.worker:self.worker.submit(self.generation,action,payload)
    def cancel(self):
        if isinstance(self.worker,LiveWorker):self.pending_cancel=self.worker.output
        self.end_comparison();self.retire();self.stage.setText('已取消');self.status.setText('已取消；实时计算会保存已推进的部分结果。回放只停止播放。')
    def poll(self):
        self.retiring=[w for w in self.retiring if w.is_alive()]
        if self.closing:
            if not self.retiring:self.poller.stop();self.close()
            return
        if self.pending_cancel and not self.retiring:
            if self.pending_cancel.is_file():
                try:
                    r=read_result(self.pending_cancel)
                    if all(old.run_id!=r.run_id for old in self.results):self.results.append(r)
                    self.show_results()
                    path=self.pending_cancel.parent/('diagnostics_'+r.run_id)
                    if path.is_dir():self.diag_dir=path;self.show_diagnostics()
                    self.status.setText(f'{TERMINAL_NAMES.get(r.status,r.status)} · 已保存结果 · 剩余 {r.metrics.remaining_count} 人')
                except Exception as exc:self.status.setText(str(exc))
            self.pending_cancel=None
        if not self.worker:return
        frame=None
        while True:
            try:frame=self.worker.frames.get_nowait()
            except queue.Empty:break
        if frame is None or frame.generation!=self.generation:return
        self.last_frame=frame
        if frame.error:self.end_comparison();self.stage.setText('运行错误');self.status.setText('无法运行：'+frame.error);return
        if frame.scenario and self.map.data != frame.scenario:
            self.map.prepareGeometryChange();self.map.data=frame.scenario;self.view.setSceneRect(self.map.boundingRect());self.view.fitInView(self.map.boundingRect(),Qt.AspectRatioMode.KeepAspectRatio)
        self.map.snapshot=frame.snapshot;self.map.opened=frame.open_exits;self.map.update()
        if frame.snapshot:
            s=frame.snapshot
            prefix=f'{frame.scenario.name} · {frame.movement_version} · {frame.scenario.width_m:g} × {frame.scenario.height_m:g} 米'
            stage='准备轨迹' if frame.preparing else ('回放中' if self.mode.currentIndex()==0 else '计算中') if frame.playing else TERMINAL_NAMES.get(s.status,'已暂停' if s.step_index else '等待开始')
            self.stage.setText(stage)
            phase=' · 对照 1/2' if self.pair_input and self.active_policy=='nearest' else ' · 对照 2/2' if self.pair_input else ''
            self.status.setText(prefix+f' · 策略 {self.active_policy}'+phase)
            refresh_monitor=(not frame.playing or frame.result is not None or self.monitor_open_exits!=frame.open_exits or time.monotonic()-self.last_monitor_time>=.1)
            if refresh_monitor:
                self.update_monitor(frame.scenario,s,frame.open_exits,frame.result)
                self.last_monitor_time=time.monotonic();self.monitor_open_exits=frame.open_exits
            if refresh_monitor and (not self.times or s.time_s>self.times[-1]):
                self.times.append(s.time_s);self.counts.append(s.evacuated_count);self.curve.setData(self.times,self.counts)
            if refresh_monitor and not frame.result:
                self.stats.setRowCount(len(self.results)+1)
                values=[frame.movement_version,self.active_policy,stage,
                        f'{s.evacuated_count/len(frame.scenario.agents):.1%}',len(s.active_positions),'计算中','计算中','结束后统计']
                self.fill_row(self.stats,len(self.results),values)
        if frame.preparing:
            self.status.setText(f'正在准备真实轨迹 · 已计算 {frame.calculated_time_s:.2f} 仿真秒 · 开始 / 继续可推进准备')
        if frame.result and self.completed_id!=frame.result.run_id:
            self.completed_id=frame.result.run_id;self.results.append(frame.result);self.show_results()
            path=getattr(self.worker,'diagnostic_path',None)
            if path:self.diag_dir=path;self.show_diagnostics()
            if self.pair_input and self.active_policy=='nearest':
                inputs=self.pair_input;playing=self.play_requested
                self._launch(*inputs,'B-v2',keep_results=True)
                if playing:self.command('play')
            elif self.pair_input:
                self.end_comparison();self.status.setText('A / B-v2 对照完成 · 两次运行使用同一场景和非策略配置；请比较完成率与时间。')

    @staticmethod
    def fill_row(table,row,values):
        for col,value in enumerate(values):
            text='未达到' if value is None else str(value)
            item=table.item(row,col)
            if item is None:table.setItem(row,col,QTableWidgetItem(text))
            elif item.text()!=text:item.setText(text)

    def update_monitor(self,scene,snapshot,opened,result=None):
        from collections import Counter
        self.map_caption.setText(f'{scene.name}  /  {scene.width_m:g} × {scene.height_m:g} 米')
        for key,value in [('time',f'{snapshot.time_s:.2f}'),('remaining',len(snapshot.active_positions)),('out',snapshot.evacuated_count)]:
            self.kpis[key].setText(str(value))
        self.progress.setValue(round(100*snapshot.evacuated_count/max(1,len(scene.agents))))
        assigned=Counter(a.target_exit_id for a in snapshot.active_positions);counts=dict(snapshot.exit_counts)
        self.exit_table.setRowCount(len(scene.exits))
        for row,e in enumerate(scene.exits):
            self.fill_row(self.exit_table,row,(e.exit_id,'开放' if e.exit_id in opened else '关闭',assigned[e.exit_id],counts.get(e.exit_id,0)))
        actual={e.event_id:e for e in result.event_log} if result else {}
        lines=[]
        for event in scene.events:
            record=actual.get(event.event_id)
            if record and record.actual_time_s is not None:note=f'实际 {record.actual_time_s:.2f} 秒'
            else:note='已到计划时刻' if snapshot.time_s>=event.requested_time_s else '尚未到时刻'
            action='重开' if getattr(event,'action','close')=='open' else '关闭'
            state='当前开放' if event.exit_id in opened else '已关闭'
            lines.append(f'{event.exit_id} {action}计划 {event.requested_time_s:g} 秒 · {note} · {state}')
        active={a.agent_id for a in snapshot.active_positions}
        waiting=sum(a.agent_id in active and a.desired_speed_m_s>0 and snapshot.time_s<a.reaction_time_s for a in scene.agents)
        stationary=sum(a.agent_id in active and a.desired_speed_m_s==0 for a in scene.agents)
        self.event_label.setText(('出口事件：'+'；'.join(lines) if lines else '出口事件：无')+f'  /  反应等待 {waiting} 人 · 静止障碍 {stationary} 人')
    def show_results(self):
        self.plot.clear();self.stats.setRowCount(len(self.results))
        for row,r in enumerate(self.results):
            m=r.metrics;values=[r.config.movement_rule_version,r.config.exit_policy,TERMINAL_NAMES.get(r.status,r.status),f'{m.completion_rate:.1%}',m.remaining_count,m.t95_s,m.t100_s,f'{m.mean_congestion_switches:.2f}']
            self.fill_row(self.stats,row,values)
            self.plot.plot([p.time_s for p in r.series],[p.evacuated_count for p in r.series],pen=pg.mkPen(['#2463eb','#da6a17'][row%2],width=2),name=r.config.exit_policy)
    def open_scene(self):
        p,_=QFileDialog.getOpenFileName(self,'连续场景 JSON','','JSON (*.json)')
        if p:
            try:
                from ..continuous.engine import validate
                validate(*load_inputs(p,self.config_path,['B-v2','nearest','B-v1'][self.policy.currentIndex()]))
                self.custom=Path(p);self.reset()
            except Exception as exc:QMessageBox.warning(self,'场景未替换',str(exc))
    def import_grid(self):
        p,_=QFileDialog.getOpenFileName(self,'导入已保存的格网场景','','JSON (*.json)')
        if p:
            try:
                scene=from_grid_scenario(load_scenario(p));path=self.output/f'import-{uuid.uuid4().hex}.json';atomic_text(path,dumps(scene));self.custom=path;self.reset()
            except Exception as exc:QMessageBox.warning(self,'导入失败',str(exc))
    def open_editor(self):
        from .main_window import MainWindow
        w=MainWindow();w.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose);self.editors.append(w);w.show()
    def open_config(self):
        p,_=QFileDialog.getOpenFileName(self,'连续策略配置','','JSON (*.json)')
        if p:
            try:
                from ..continuous.engine import validate
                validate(*load_inputs(self.scene_path(),p,['B-v2','nearest','B-v1'][self.policy.currentIndex()]))
                self.config_path=Path(p);self.reset()
            except Exception as exc:QMessageBox.warning(self,'配置未替换',str(exc))
    def save_scene(self):
        if not self.map.data:return
        p,_=QFileDialog.getSaveFileName(self,'保存连续场景','continuous-scene.json','JSON (*.json)')
        if p:atomic_text(p,dumps(self.map.data))
    def open_result(self):
        p,_=QFileDialog.getOpenFileName(self,'连续历史结果（可追加两份对照）','','JSON (*.json)')
        if not p:return
        try:
            result=read_result(p);self.retire();self.diag_dir=None;self.results=(self.results+[result])[-2:];self.show_results()
            closed=set()
            for record in result.event_log:
                if record.actual_time_s is not None:
                    event=next(e for e in result.scenario.events if e.event_id==record.event_id)
                    if getattr(event,'action','close')=='open':closed.discard(event.exit_id)
                    else:closed.add(event.exit_id)
            self.map.prepareGeometryChange();self.map.data=result.scenario;self.map.snapshot=result.final_snapshot;self.map.opened=tuple(e.exit_id for e in result.scenario.exits if e.exit_id not in closed);self.map.update()
            self.view.setSceneRect(self.map.boundingRect());self.stage.setText('历史结果');self.update_monitor(result.scenario,result.final_snapshot,self.map.opened,result)
            self.view.fitInView(self.map.boundingRect(),Qt.AspectRatioMode.KeepAspectRatio)
            self.status.setText('历史结果 · '+result.program_version+' / '+result.config.exit_policy+' · 保留原始来源')
        except Exception as exc:QMessageBox.warning(self,'读取失败',str(exc))
    def export(self):
        if not self.results:return
        p=QFileDialog.getExistingDirectory(self,'保存结果包')
        if p:
            try:self.status.setText(str(export_result(p,self.results[-1],self.diag_dir)))
            except Exception as exc:QMessageBox.warning(self,'保存失败',str(exc))
    def export_report(self):
        if not self.results:return
        p,_=QFileDialog.getSaveFileName(self,'连续模型报告','continuous-report.html','HTML (*.html)')
        if p:atomic_text(p,report_html(self.results))
    def open_diagnostics(self):
        p=QFileDialog.getExistingDirectory(self,'诊断 CSV 目录')
        if p:self.diag_dir=Path(p);self.show_diagnostics()
    def show_diagnostics(self,*_):
        if not self.diag_dir:return
        p=self.diag_dir/(self.diag_type.currentText()+'.csv')
        try:
            with p.open(encoding='utf-8-sig',newline='') as f:rows=list(csv.reader(f))
            header=rows[0] if rows else [];body=rows[1:];self.diag_table.clear();self.diag_table.setColumnCount(len(header));self.diag_table.setHorizontalHeaderLabels(header);self.diag_table.setRowCount(min(1000,len(body)))
            for i,row in enumerate(body[:1000]):
                for j,value in enumerate(row):self.diag_table.setItem(i,j,QTableWidgetItem(value))
            self.diag_info.setText(f'{p.name} · 共 {len(body)} 行，预览前 1000 行。外部目录的运行归属需自行核对；导出保留原文件。')
            self.diag_plot.clear()
            records=[dict(zip(header,row)) for row in body]
            name=self.diag_type.currentText()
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
                for i,key in enumerate(groups):
                    points=[r for r in records if r.get(group,'')==key and r.get(field) not in ('',None) and r.get('phase','step_end')=='step_end']
                    self.diag_plot.plot([float(r.get('time_s') or 0) for r in points],[float(r[field]) for r in points],pen=pg.mkPen(pg.intColor(i),width=2),name=key)
                self.diag_plot.setLabel('bottom','仿真时间',units='s');self.diag_plot.setLabel('left',{'assigned':'分配人数','departures_last_second':'近 1 秒离场人数','population':'区域人数'}[field])
        except Exception as exc:self.diag_info.setText(str(exc))
    def closeEvent(self,event):
        if self.closing and not self.retiring:event.accept();return
        event.ignore();self.closing=True;self.retire();self.status.setText('正在停止计算与轨迹准备…')


def main():
    app=QApplication.instance() or QApplication(sys.argv);app.setApplicationName('SafeFlow');app.setOrganizationName('SmartEvac')
    w=ContinuousWindow();w.show();return app.exec()
