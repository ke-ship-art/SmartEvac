from dataclasses import replace
import math
from pathlib import Path
from PySide6.QtCore import Qt, QThread, Signal, QTimer, Slot, QSignalBlocker, QSize
from PySide6.QtGui import QColor, QFont, QFontMetrics
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QHBoxLayout, QVBoxLayout, QGridLayout,
    QPushButton, QLabel, QComboBox, QSpinBox, QFileDialog, QMessageBox,
    QSplitter, QTableWidget, QTableWidgetItem, QHeaderView, QFrame, QSizePolicy, QButtonGroup,
)
import pyqtgraph as pg
from ..storage.files import load_scenario, save_scenario, load_result, export_bundle, atomic_text
from ..storage.models import SimulationConfig
from .. import validate_scenario
from ..core.generation import generate_population
from ..application.scenarios import classroom, auditorium, bottleneck, room
from ..application.editing import paint_cell
from ..application.desktop_worker import SimulationWorker
from ..reporting.html import render_report, number, paired_compatible, STATUS
from .canvas import MapView
from .fonts import ensure_font
from .theme import DENSITY_GRADIENT_CSS, WorkbenchCheckBox, apply_light_theme, vector_icon


class _GridPeopleAxis(pg.AxisItem):
    """Integer-only Y axis for cumulative evacuation counts."""

    def tickValues(self, minimum, maximum, size):
        levels = super().tickValues(minimum, maximum, size)
        integer_levels = [(spacing, values) for spacing, values in levels if spacing >= 1]
        if integer_levels:
            return integer_levels
        lo = max(0, math.floor(minimum))
        hi = max(lo + 1, math.ceil(maximum))
        return [(1, [float(v) for v in range(lo, hi + 1)])]

    def tickStrings(self, values, scale, spacing):
        return [str(round(v)) if abs(v - round(v)) < 1e-8 else '' for v in values]


def _fit_screen_geometry(window, max_w=1320, max_h=780):
    screen = QApplication.primaryScreen()
    avail = screen.availableGeometry() if screen is not None else None
    w = min(max_w, max(980, avail.width() - 28)) if avail else 1280
    h = min(max_h, max(640, avail.height() - 42)) if avail else 760
    window.resize(w, h)
    window.setMinimumSize(940, 620)


class MainWindow(QMainWindow):
    start_requested = Signal(object, object, bool)
    play_requested = Signal(bool)
    step_requested = Signal()
    cancel_requested = Signal()
    speed_requested = Signal(float)
    compare_requested = Signal(object, object)

    def __init__(self, open_continuous=None):
        super().__init__()
        ensure_font(QApplication.instance())
        self.setWindowTitle('SafeFlow · 格网场景编辑器')
        _fit_screen_geometry(self)
        self.scene_data = generate_population(classroom(), 200, 0)
        self.results = []
        self.calibrations = {}
        self.snapshot = None
        self.run_id = None
        self.dirty = False
        self.busy = False
        self.live = False
        self.closing = False
        self.reset_pending = False
        self.app_state = 'READY'
        self.current_strategy = 'A'
        self.times = []
        self.counts = []

        self.thread = QThread(self)
        self.worker = SimulationWorker()
        self.worker.moveToThread(self.thread)
        self.thread.finished.connect(self.worker.deleteLater)
        self.start_requested.connect(self.worker.start_run)
        self.play_requested.connect(self.worker.set_playing)
        self.step_requested.connect(self.worker.single_step)
        self.cancel_requested.connect(self.worker.cancel)
        self.speed_requested.connect(self.worker.set_speed)
        self.compare_requested.connect(self.worker.compare)
        self.worker.snapshot.connect(self.on_snapshot)
        self.worker.state.connect(self.on_state)
        self.worker.finished.connect(self.on_finished)
        self.worker.comparison.connect(self.on_comparison)
        self.worker.failed.connect(self.on_error)
        self.worker.calibrated.connect(self.on_calibrated)
        self.worker.phase.connect(self.on_phase)
        self.thread.start()

        self._build(open_continuous)
        self._preset_index = 0
        self.presets.currentIndexChanged.connect(self.select_preset)
        self.view.set_map(self.scene_data, fit=True)
        self.clear_plot()
        self.update_controls()
        QTimer.singleShot(0, self._fit_map)

    def _fit_map(self):
        self.view.fitInView(self.view.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def button(self, layout, text, callback, *, icon=None, icon_color='#17243b', tooltip=''):
        btn = QPushButton(text)
        btn.setFixedHeight(30)
        if icon:
            btn.setIcon(vector_icon(icon, icon_color, 13))
            btn.setIconSize(QSize(13, 13))
        if tooltip:
            btn.setToolTip(tooltip)
        btn.clicked.connect(callback)
        if layout is not None:
            layout.addWidget(btn)
        return btn

    def send_to_continuous(self, callback):
        try:
            callback(self.scene_data)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            QMessageBox.warning(self, '无法打开连续场景', str(exc))

    def _build_toolbar(self, open_continuous):
        bar = QFrame()
        bar.setObjectName('surface')
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 6, 12, 6)
        row.setSpacing(8)

        title = QLabel('SafeFlow 格网编辑器')
        title.setObjectName('workbenchTitle')
        title.setToolTip('教学与算法比较工具 · 四邻域保守同步模型 · 未作真实建筑安全标定')
        row.addWidget(title)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.VLine)
        sep.setObjectName('vDivider')
        row.addWidget(sep)

        preset_lbl = QLabel('预设')
        preset_lbl.setObjectName('secondary')
        row.addWidget(preset_lbl)
        self.presets = QComboBox()
        self.presets.setAccessibleName('预设场景')
        self.presets.addItems(['教室', '报告厅', '窄通道', '空白房间'])
        self.presets.setPlaceholderText('导入场景')
        self.presets.setFixedHeight(30)
        row.addWidget(self.presets)
        self.preset_button = self.button(row, '重设', self.preset, icon='return', tooltip='重新加载所选预设并按当前人数重置')
        self.open_scene_button = self.button(row, '打开场景 JSON', self.open_scene, tooltip='从磁盘打开场景 JSON 文件替换当前地图')
        self.open_result_button = self.button(row, '打开结果 JSON', self.open_history, tooltip='从磁盘打开已运行过的结果 JSON 并还原其场景与图表')
        row.addStretch(1)

        if open_continuous is not None:
            self.open_continuous_button = self.button(
                row, '在连续工作台打开', lambda: self.send_to_continuous(open_continuous),
                icon='fit', tooltip='将当前格网场景转为连续空间并在连续工作台中仿真',
            )
            self.open_continuous_button.setObjectName('accentOutline')
        return bar

    def _build_canvas_card(self):
        self.edit_panel = QFrame()
        self.edit_panel.setObjectName('surface')
        card_box = QVBoxLayout(self.edit_panel)
        card_box.setContentsMargins(12, 8, 12, 8)
        card_box.setSpacing(6)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        self.scene_label = QLabel()
        self.scene_label.setObjectName('sectionTitle')
        self.scene_label.setMinimumWidth(140)
        header.addWidget(self.scene_label, 1)

        self.tool = QComboBox(self)
        self.tool.setAccessibleName('绘图工具')
        self.tool.addItems(['画墙', '擦除', '出口'])
        self.tool.hide()

        tool_strip = QFrame()
        tool_strip.setObjectName('toolSegment')
        seg_box = QHBoxLayout(tool_strip)
        seg_box.setContentsMargins(2, 2, 2, 2)
        seg_box.setSpacing(2)
        self.tool_group = QButtonGroup(self)
        self.tool_group.setExclusive(True)
        self.tool_buttons = []
        tool_tips = (
            '在网格内点击或拖动绘制墙体',
            '擦除网格内墙体或恢复边界',
            '在非拐角边界绘制出口（相邻格合并，最多 4 个、单宽 4 格）',
        )
        for idx, (label, tip) in enumerate(zip(('画墙', '擦除', '出口'), tool_tips)):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setChecked(idx == 0)
            btn.setFixedHeight(24)
            btn.setObjectName('toolBtn')
            btn.setToolTip(tip)
            self.tool_group.addButton(btn, idx)
            seg_box.addWidget(btn)
            self.tool_buttons.append(btn)
        self.tool_group.idClicked.connect(self.tool.setCurrentIndex)
        self.tool.currentIndexChanged.connect(lambda idx: self.tool_buttons[idx].setChecked(True) if 0 <= idx < len(self.tool_buttons) else None)
        header.addWidget(tool_strip)

        self.clear_people_button = self.button(header, '清空人员', self.clear_people, tooltip='清除地图上所有行人的初始位置')
        self.clear_people_button.setFixedHeight(28)

        self.heat = WorkbenchCheckBox('密度')
        self.heat.setToolTip('运行完成后叠加显示时间平均人群密度热力图（0–4+ 人/m²，浅黄低→赤红高）')
        self.heat.toggled.connect(self.toggle_heat)
        header.addWidget(self.heat)

        self.density_legend = QLabel('0—4+ 人/m²')
        self.density_legend.setObjectName('densityLegend')
        self.density_legend.setToolTip('浅黄低密度 · 赤红高密度（仅作可视化参考）')
        header.addWidget(self.density_legend)

        self.fit_button = self.button(header, '适应窗口', self._fit_map, icon='fit', tooltip='缩放画布以完整显示地图')
        self.fit_button.setFixedHeight(28)
        card_box.addLayout(header)

        self.view = MapView()
        self.view.setObjectName('mapCanvas')
        self.view.setToolTip('左键点击或拖动涂画 · 滚轮缩放 · 出口绘于边界（改图将清除现有关闭事件）')
        self.view.edit.connect(self.paint)
        card_box.addWidget(self.view, 1)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(8)
        self.phase_label = QLabel('实时动画 · 蓝/橙圆点代表对应出口的人员')
        self.phase_label.setObjectName('secondary')
        footer.addWidget(self.phase_label, 1)
        hint_lbl = QLabel('左键绘图 · 滚轮缩放 · 出口需绘于边界')
        hint_lbl.setObjectName('mutedHint')
        footer.addWidget(hint_lbl)
        card_box.addLayout(footer)
        return self.edit_panel

    def _build_right_dock(self):
        dock = QFrame()
        dock.setObjectName('surface')
        dock.setFixedWidth(322)
        box = QVBoxLayout(dock)
        box.setContentsMargins(12, 10, 12, 10)
        box.setSpacing(8)

        # Section 1: Run parameters (settings stays enabled when running; inputs lock individually)
        self.settings = QWidget()
        s_box = QVBoxLayout(self.settings)
        s_box.setContentsMargins(0, 0, 0, 0)
        s_box.setSpacing(6)
        s_title = QLabel('运行参数')
        s_title.setObjectName('sectionTitle')
        s_box.addWidget(s_title)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(0, 5)
        grid.setColumnStretch(1, 4)
        self.population = QSpinBox()
        self.population.setRange(1, 300)
        self.population.setValue(200)
        self.seed = QSpinBox()
        self.seed.setRange(0, 2147483647)
        self.strategy = QComboBox()
        self.strategy.addItems(['A 静态最短路', 'B 拥堵感知'])
        self.timeout = QSpinBox()
        self.timeout.setRange(10, 3600)
        self.timeout.setValue(600)
        self.timeout.setSuffix(' 秒')

        for col, (lbl_text, widget) in enumerate((('人数', self.population), ('种子', self.seed))):
            cell = QHBoxLayout()
            cell.setSpacing(4)
            lbl = QLabel(lbl_text)
            lbl.setObjectName('secondary')
            cell.addWidget(lbl)
            widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            cell.addWidget(widget, 1)
            grid.addLayout(cell, 0, col)

        strat_cell = QHBoxLayout()
        strat_cell.setSpacing(4)
        s_lbl = QLabel('策略')
        s_lbl.setObjectName('secondary')
        strat_cell.addWidget(s_lbl)
        self.strategy.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        strat_cell.addWidget(self.strategy, 1)
        grid.addLayout(strat_cell, 1, 0)

        time_cell = QHBoxLayout()
        time_cell.setSpacing(4)
        t_lbl = QLabel('超时')
        t_lbl.setObjectName('secondary')
        time_cell.addWidget(t_lbl)
        self.timeout.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        time_cell.addWidget(self.timeout, 1)
        grid.addLayout(time_cell, 1, 1)

        s_box.addLayout(grid)
        self.generate_button = self.button(s_box, '按当前人数生成分布', self.generate, tooltip='按人数与随机种子重新生成初始行人位置')
        box.addWidget(self.settings)

        div1 = QFrame()
        div1.setFrameShape(QFrame.Shape.HLine)
        div1.setObjectName('hDivider')
        box.addWidget(div1)

        # Section 2: Simulation controls & A/B compare
        ctrl_head = QHBoxLayout()
        ctrl_head.setContentsMargins(0, 0, 0, 0)
        c_title = QLabel('仿真控制')
        c_title.setObjectName('sectionTitle')
        ctrl_head.addWidget(c_title, 1)
        self.status_label = QLabel('就绪')
        self.status_label.setObjectName('stageBadge')
        self.status_label.setProperty('stageKind', 'ready')
        ctrl_head.addWidget(self.status_label)
        box.addLayout(ctrl_head)

        speed_row = QHBoxLayout()
        speed_row.setContentsMargins(0, 0, 0, 0)
        speed_row.setSpacing(6)
        sp_lbl = QLabel('倍速')
        sp_lbl.setObjectName('secondary')
        speed_row.addWidget(sp_lbl)
        self.speed = QComboBox()
        self.speed.addItems(['0.5×', '1×', '2×', '4×', '10×', '30×'])
        self.speed.setCurrentIndex(1)
        self.speed.setFixedHeight(30)
        self.speed.currentIndexChanged.connect(lambda: self.speed_requested.emit(float(self.speed.currentText()[:-1])))
        speed_row.addWidget(self.speed)
        self.compare_button = self.button(
            speed_row, '播放 A/B 对照', self.compare, icon='compare',
            tooltip='在同一起始人群下依次运行策略 A 和策略 B 并比较结果',
        )
        speed_row.setStretchFactor(self.compare_button, 1)
        box.addLayout(speed_row)

        btns = QGridLayout()
        btns.setContentsMargins(0, 0, 0, 0)
        btns.setSpacing(6)
        self.run_button = self.button(None, '运行', self.run, icon='play', icon_color='#ffffff')
        self.run_button.setObjectName('primaryButton')
        self.pause_button = self.button(None, '暂停', self.pause, icon='pause')
        self.reset_button = self.button(None, '重置', self.reset, icon='return')
        self.step_button = self.button(None, '单步', self.step, icon='step')
        self.cancel_button = self.button(None, '取消', self.cancel)
        btns.addWidget(self.run_button, 0, 0, 1, 2)
        btns.addWidget(self.pause_button, 0, 2, 1, 1)
        btns.addWidget(self.reset_button, 0, 3, 1, 1)
        btns.addWidget(self.step_button, 1, 0, 1, 2)
        btns.addWidget(self.cancel_button, 1, 2, 1, 2)
        box.addLayout(btns)

        box.addStretch(1)

        div2 = QFrame()
        div2.setFrameShape(QFrame.Shape.HLine)
        div2.setObjectName('hDivider')
        box.addWidget(div2)

        arch = QGridLayout()
        arch.setContentsMargins(0, 0, 0, 0)
        arch.setSpacing(6)
        self.save_scene_button = self.button(None, '保存场景', self.save_scene, tooltip='将当前画布地图与初始人群保存为场景 JSON')
        self.second_button = self.button(None, '叠加对比结果', self.open_second, tooltip='保留当前结果并叠入另一份结果 JSON 做曲线对比')
        self.report_button = self.button(None, '导出 HTML 报告', self.report, tooltip='将当前结果导出为离线 HTML 报告')
        self.bundle_button = self.button(None, '保存完整结果包', self.bundle, icon='export', tooltip='导出当前结果的完整数据、图表、报告与校验清单')
        arch.addWidget(self.save_scene_button, 0, 0)
        arch.addWidget(self.second_button, 0, 1)
        arch.addWidget(self.report_button, 1, 0)
        arch.addWidget(self.bundle_button, 1, 1)
        box.addLayout(arch)
        return dock

    def _build_bottom_dock(self):
        bottom = QSplitter(Qt.Orientation.Horizontal)
        bottom.setChildrenCollapsible(False)

        plot_card = QFrame()
        plot_card.setObjectName('surface')
        p_box = QVBoxLayout(plot_card)
        p_box.setContentsMargins(8, 6, 8, 6)
        p_box.setSpacing(2)
        pg.setConfigOptions(antialias=True, foreground='#475569')
        self.plot = pg.PlotWidget(
            background='w',
            axisItems={'left': _GridPeopleAxis(orientation='left')},
        )
        self.plot.setMinimumHeight(145)
        self.plot.setLimits(xMin=0, yMin=0, minXRange=1, minYRange=1)
        self.plot.setMouseEnabled(x=False, y=False)
        self.plot.setMenuEnabled(False)
        self.plot.hideButtons()
        self.plot.getPlotItem().layout.setContentsMargins(2, 6, 12, 6)
        self.plot.setLabel('bottom', '仿真时间（秒）', **{'font-size': '9pt', 'color': '#334155'})
        self.plot.setLabel('left', '累计离场人数', **{'font-size': '9pt', 'color': '#334155'})
        tick_font = QFont(QApplication.font())
        tick_font.setPixelSize(11)
        for name in ('left', 'bottom'):
            axis = self.plot.getAxis(name)
            axis.setTextPen('#334155')
            axis.setPen('#cbd5e1')
            axis.setStyle(tickFont=tick_font, hideOverlappingLabels=False, maxTickLevel=1,
                          **({'tickTextOffset': 2} if name == 'bottom' else {}))
            axis.enableAutoSIPrefix(False)
        self.plot.getAxis('left').setWidth(46)
        self.plot.addLegend(offset=(8, 3), verSpacing=0, labelTextSize='12px')
        self.plot.showGrid(x=True, y=True, alpha=.15)
        self.curve = self.plot.plot([], [], pen=pg.mkPen('#2463eb', width=2), name='当前运行')
        p_box.addWidget(self.plot, 1)
        bottom.addWidget(plot_card)

        table_card = QFrame()
        table_card.setObjectName('surface')
        t_box = QVBoxLayout(table_card)
        t_box.setContentsMargins(10, 8, 10, 8)
        t_box.setSpacing(6)
        t_head = QHBoxLayout()
        t_head.setContentsMargins(0, 0, 0, 0)
        t_title = QLabel('策略评估结果')
        t_title.setObjectName('sectionTitle')
        t_head.addWidget(t_title)
        self.metrics_summary = QLabel('待运行 · 可直接运行或进行 A/B 对照')
        self.metrics_summary.setObjectName('secondary')
        self.metrics_summary.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        t_head.addWidget(self.metrics_summary, 1)
        t_box.addLayout(t_head)

        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(['策略', '状态', '完成率', '剩余', 'T95 (秒)', 'T100 (秒)', '等待 (秒)', '峰值密度'])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.horizontalHeader().setFixedHeight(26)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setMinimumSectionSize(44)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        t_box.addWidget(self.table, 1)
        bottom.addWidget(table_card)
        bottom.setSizes([580, 720])
        bottom.setStretchFactor(0, 5)
        bottom.setStretchFactor(1, 6)
        return bottom

    def _style_editor(self):
        self.setStyleSheet(self.styleSheet() + f'''
            QMainWindow {{ background: #eef2f7; }}
            QLabel#workbenchTitle, QLabel#sectionTitle {{ font-size: 14px; font-weight: 700; color: #17243b; }}
            QLabel#secondary {{ font-size: 12px; color: #475569; }}
            QLabel#mutedHint {{ font-size: 11px; color: #64748b; }}
            QFrame#surface {{ background: #ffffff; border: 1px solid #d5dfec; border-radius: 8px; }}
            QFrame#toolSegment {{ background: #edf2f8; border: 1px solid #cbd5e1; border-radius: 6px; }}
            QPushButton#toolBtn {{ border: none; background: transparent; color: #334155; border-radius: 4px; padding: 0 10px; font-weight: 500; }}
            QPushButton#toolBtn:hover {{ background: #e2e8f0; color: #17243b; }}
            QPushButton#toolBtn:checked {{ background: #2463eb; color: #ffffff; font-weight: 600; }}
            QPushButton#toolBtn:disabled {{ color: #94a3b8; }}
            QPushButton#toolBtn:checked:disabled {{ background: #94a3b8; color: #ffffff; }}
            QFrame#vDivider {{ color: #d5dfec; max-width: 1px; margin: 2px 2px; }}
            QFrame#hDivider {{ color: #e2e8f0; max-height: 1px; }}
            QGraphicsView#mapCanvas {{ border: 1px solid #cbd5e1; border-radius: 6px; background: #e3ebf5; }}
            QPushButton {{ padding: 0 10px; }}
            QPushButton#primaryButton {{ background: #2463eb; border-color: #2463eb; color: #ffffff; font-weight: 600; }}
            QPushButton#primaryButton:hover {{ background: #1d4ed8; border-color: #1d4ed8; }}
            QPushButton#primaryButton:disabled {{ background: #cbd5e1; border-color: #cbd5e1; color: #64748b; }}
            QPushButton#accentOutline {{ color: #1d4ed8; border-color: #93c5fd; background: #eff6ff; font-weight: 600; }}
            QPushButton#accentOutline:hover {{ background: #dbeafe; border-color: #60a5fa; }}
            QLabel#stageBadge {{ background: #e8eef6; color: #334155; border-radius: 5px; padding: 2px 8px; font-size: 12px; font-weight: 600; }}
            QLabel#stageBadge[stageKind="running"] {{ background: #dbeafe; color: #1d4ed8; }}
            QLabel#stageBadge[stageKind="paused"] {{ background: #e0e7ff; color: #3730a3; }}
            QLabel#stageBadge[stageKind="completed"] {{ background: #dcfce7; color: #15803d; }}
            QLabel#stageBadge[stageKind="warning"] {{ background: #fef3c7; color: #b45309; }}
            QLabel#stageBadge[stageKind="error"] {{ background: #fee2e2; color: #b91c1c; }}
            QLabel#densityLegend {{ color: #17243b; font-size: 11px; font-weight: 600; padding: 2px 8px; border-radius: 4px;
                border: 1px solid #d5dfec; background: {DENSITY_GRADIENT_CSS}; }}
        ''')

    def _build(self, open_continuous=None):
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(6)

        outer.addWidget(self._build_toolbar(open_continuous))

        workspace = QSplitter(Qt.Orientation.Vertical)
        workspace.setChildrenCollapsible(False)

        top = QWidget()
        top_box = QHBoxLayout(top)
        top_box.setContentsMargins(0, 0, 0, 0)
        top_box.setSpacing(8)
        top_box.addWidget(self._build_canvas_card(), 1)
        top_box.addWidget(self._build_right_dock())

        workspace.addWidget(top)
        workspace.addWidget(self._build_bottom_dock())
        workspace.setStretchFactor(0, 5)
        workspace.setStretchFactor(1, 2)
        workspace.setSizes([500, 195])
        outer.addWidget(workspace, 1)

        apply_light_theme(self)
        self._style_editor()
        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().showMessage('就绪：可绘制墙体或出口，也可直接点击「运行」。')

    def _set_stage(self, text, kind='ready'):
        self.status_label.setText(text)
        self.status_label.setProperty('stageKind', kind)
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)

    def _fill_table_row(self, row, values):
        mono = QFont('Consolas')
        mono.setStyleHint(QFont.StyleHint.Monospace)
        mono.setPixelSize(12)
        base = self.table.font()
        for col, value in enumerate(values):
            text = str(value)
            item = QTableWidgetItem(text)
            if col >= 2:
                item.setFont(mono)
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            else:
                item.setFont(base)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter if col == 1 else (Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter))
            if col == 0:
                color = '#2463eb' if text.startswith('A') else '#da6a17'
                item.setForeground(QColor(color))
            self.table.setItem(row, col, item)

    def config(self):
        return SimulationConfig(
            strategy='AB'[self.strategy.currentIndex()],
            motion_seed=self.seed.value(),
            max_steps=self.timeout.value() * 4,
        )

    def confirm_discard(self):
        return not self.dirty or QMessageBox.question(self, '未保存场景', '场景尚未保存，继续会放弃当前修改。是否继续？') == QMessageBox.StandardButton.Yes

    def replace_scene(self, scene, dirty=False):
        self.scene_data, self.snapshot, self.results = scene, None, []
        self.dirty, self.run_id, self.live = dirty, None, False
        self.app_state = 'READY'
        self.phase_label.setText('实时动画 · 蓝/橙圆点代表对应出口的人员')
        self.metrics_summary.setText('待运行 · 可直接运行或进行 A/B 对照')
        self.calibrations = {}
        preset_ids = ['classroom', 'auditorium', 'bottleneck-1', 'room']
        self._preset_index = preset_ids.index(scene.scenario_id) if scene.scenario_id in preset_ids else -1
        with QSignalBlocker(self.presets):
            self.presets.setCurrentIndex(self._preset_index)
        self.table.setRowCount(0)
        self.clear_plot()
        self.view.set_map(scene, fit=True)
        self.update_controls()

    def clear_plot(self):
        self.plot.clear()
        self.curve = self.plot.plot([], [], pen=pg.mkPen('#2463eb', width=2), name='当前运行')
        self.times, self.counts = [], []
        total = max(1, len(self.scene_data.agents)) if self.scene_data else 1
        self.plot.setXRange(0, 60, padding=0)
        self.plot.setYRange(0, total, padding=0)

    def preset(self):
        if self.busy:
            return False
        if self.presets.currentIndex() < 0:
            return False
        if not self.confirm_discard():
            return False
        try:
            scene = [classroom, auditorium, bottleneck, room][self.presets.currentIndex()]()
            if self.presets.currentIndex() != 3:
                scene = generate_population(scene, self.population.value(), self.seed.value())
            self.replace_scene(scene, False)
            return True
        except Exception as exc:
            self.show_error(exc)
            return False

    @Slot(int)
    def select_preset(self, index):
        previous = self._preset_index
        if not self.preset():
            with QSignalBlocker(self.presets):
                self.presets.setCurrentIndex(previous)

    def open_scene(self):
        if not self.confirm_discard():
            return
        path, _ = QFileDialog.getOpenFileName(self, '打开场景', '', 'JSON (*.json)')
        if path:
            try:
                self.replace_scene(load_scenario(path))
            except Exception as exc:
                self.show_error(exc)

    def save_scene(self):
        path, _ = QFileDialog.getSaveFileName(self, '保存场景', 'scenario.json', 'JSON (*.json)')
        if path:
            try:
                save_scenario(path, self.scene_data)
                self.dirty = False
                self.statusBar().showMessage('场景已保存')
            except Exception as exc:
                self.show_error(exc)

    def paint(self, x, y):
        if self.busy or self.live or self.results:
            return
        try:
            scene = paint_cell(self.scene_data, x, y, ['wall', 'erase', 'exit'][self.tool.currentIndex()])
            if scene is not self.scene_data:
                self.scene_data, self.dirty = scene, True
                self.view.set_map(scene)
        except ValueError as exc:
            self.statusBar().showMessage(str(exc), 4000)

    def clear_people(self):
        self.replace_scene(replace(self.scene_data, agents=()), True)

    def generate(self):
        try:
            scene = generate_population(self.scene_data, self.population.value(), self.seed.value())
            self.replace_scene(scene, True)
        except Exception as exc:
            self.show_error(exc)

    def begin(self, play):
        try:
            validate_scenario(self.scene_data, for_run=True).require_valid()
            self.results = []
            self.table.setRowCount(0)
            self.clear_plot()
            self.busy, self.live, self.run_id = True, True, None
            self.app_state = 'PREPARING'
            self.update_controls()
            self.start_requested.emit(self.scene_data, self.config(), play)
        except Exception as exc:
            self.show_error(exc)

    def run(self):
        if self.live:
            self.play_requested.emit(True)
        else:
            self.begin(True)

    def pause(self):
        self.pause_button.setEnabled(False)
        self.play_requested.emit(False)

    def step(self):
        if not self.live:
            self.begin(False)
            self.step_requested.emit()
        else:
            self.step_requested.emit()

    def cancel(self):
        self.worker.cancel_event.set()
        self.cancel_requested.emit()

    def reset(self):
        if self.live:
            self.reset_pending = True
            self.cancel()
        else:
            self.replace_scene(self.scene_data, self.dirty)

    def compare(self):
        try:
            validate_scenario(self.scene_data, for_run=True).require_valid()
            self.worker.cancel_event.clear()
            self.results = []
            self.table.setRowCount(0)
            self.clear_plot()
            self.snapshot, self.run_id = None, None
            self.busy, self.live = True, True
            self.app_state = 'COMPARING'
            self.update_controls()
            self.phase_label.setText('正在标定出口能力，随后依次播放策略 A 与 B…')
            self.compare_requested.emit(self.scene_data, self.config())
        except Exception as exc:
            self.show_error(exc)

    @Slot(str, str)
    def on_phase(self, strategy, run_id):
        self.current_strategy = strategy
        self.run_id, self.snapshot = run_id, None
        if not self.times:
            self.plot.removeItem(self.curve)
        self.times, self.counts = [], []
        self.curve = self.plot.plot(
            [], [], pen=pg.mkPen('#2463eb' if strategy == 'A' else '#da6a17', width=2),
            name=f'策略 {strategy}',
        )
        self.phase_label.setText(f'正在播放策略 {strategy} · 圆点为行人 · 短线表示最近移动方向')
        self.view.set_map(self.scene_data)

    @Slot(object)
    def on_snapshot(self, snapshot):
        if self.run_id is None:
            self.run_id = snapshot.run_id
        if snapshot.run_id != self.run_id:
            return
        if self.snapshot and self.snapshot.run_id == snapshot.run_id and snapshot.step_index < self.snapshot.step_index:
            return
        self.snapshot = snapshot
        self.view.set_map(self.scene_data, snapshot)
        if not self.times or snapshot.time_s != self.times[-1]:
            self.times.append(snapshot.time_s)
            self.counts.append(snapshot.evacuated_count)
            self.curve.setData(self.times, self.counts)
            self.plot.enableAutoRange(x=True, y=False)
            self.plot.setYRange(0, max(1, len(self.scene_data.agents)), padding=0.04)
        counts = '  '.join(f'{e}:{n}' for e, n in snapshot.exit_counts)
        self._set_stage('已暂停' if self.app_state == 'PAUSED' else '运行中',
                        'paused' if self.app_state == 'PAUSED' else 'running')
        self.metrics_summary.setText(f'{snapshot.time_s:.2f} 秒 · 离场 {snapshot.evacuated_count}/{len(self.scene_data.agents)} · {counts}')
        self.table.setRowCount(1)
        self._fill_table_row(0, [
            self.current_strategy,
            '已暂停' if self.app_state == 'PAUSED' else '运行中',
            f'{snapshot.evacuated_count/max(1, len(self.scene_data.agents)):.1%}',
            str(len(snapshot.active_positions)),
            '—', '—', '—', '—',
        ])

    @Slot(str)
    def on_state(self, state):
        self.app_state = state
        if self.table.rowCount() and self.table.item(0, 1):
            self.table.item(0, 1).setText('已暂停' if state == 'PAUSED' else '运行中')
        self.update_controls()

    @Slot(object)
    def on_calibrated(self, evidence):
        self.calibrations = evidence

    @Slot(object)
    def on_finished(self, result):
        self.busy = self.live = False
        if self.reset_pending:
            self.reset_pending = False
            self.replace_scene(self.scene_data, self.dirty)
            if self.closing:
                self.shutdown()
            return
        self.results = [result]
        self.app_state = 'COMPLETED' if result.status == 'completed' else 'RESULT'
        self.display_results()
        if self.closing:
            self.shutdown()

    @Slot(object)
    def on_comparison(self, results):
        self.busy = self.live = False
        if self.reset_pending:
            self.reset_pending = False
            self.replace_scene(self.scene_data, self.dirty)
            if self.closing:
                self.shutdown()
            return
        self.results = list(results)
        self.app_state = 'RESULT'
        self.display_results()
        if self.closing:
            self.shutdown()

    def display_results(self):
        self.clear_plot()
        self.plot.removeItem(self.curve)
        self.phase_label.setText('运行结束 · 地图展示时间平均密度和终态 · 点击「重置」可重新编辑')
        self.table.setRowCount(len(self.results))
        for i, r in enumerate(self.results):
            m = r.metrics
            self._fill_table_row(i, [
                r.config.strategy,
                STATUS.get(r.status, r.status),
                f'{m.completion_rate:.1%}',
                str(m.remaining_count),
                number(m.t95_s),
                number(m.t100_s),
                number(m.mean_blocked_wait_s),
                number(m.max_local_density_per_m2),
            ])
            self.plot.plot(
                [p.time_s for p in r.series],
                [p.evacuated_count for p in r.series],
                pen=pg.mkPen(['#2463eb', '#da6a17'][i % 2], width=2),
                name=f'策略 {r.config.strategy}',
            )
        self.plot.enableAutoRange()
        if self.results:
            r = self.results[0]
            self.snapshot = r.final_snapshot
            self.view.set_map(r.scenario, r.final_snapshot, r.heatmap)
            status_text = STATUS.get(r.status, r.status)
            kind = 'completed' if r.status == 'completed' else ('warning' if r.status in ('cancelled', 'timeout') else 'ready')
            self._set_stage(status_text, kind)
            summary = f'{status_text} · 剩余 {r.metrics.remaining_count} 人 · {r.termination_reason or "全部离场"}'
            if len(self.results) > 1:
                summary += ' · ' + ('同输入配对结果' if paired_compatible(self.results) else '非同输入对照')
            self.metrics_summary.setText(summary)
        else:
            self.snapshot = None
            self.view.set_map(self.scene_data)
            self._set_stage('已取消', 'warning')
            self.phase_label.setText('已取消对比 · 可继续编辑地图或重新运行')
            self.metrics_summary.setText('对比已取消 · 尚未完成任何策略运行')
        self.update_controls()

    def open_history(self):
        if not self.confirm_discard():
            return
        path, _ = QFileDialog.getOpenFileName(self, '打开完整运行结果', '', 'JSON (*.json)')
        if path:
            try:
                result = load_result(path)
                self.replace_scene(result.scenario)
                self.results = [result]
                self.app_state = 'RESULT'
                self.display_results()
            except Exception as exc:
                self.show_error(exc)

    def open_second(self):
        path, _ = QFileDialog.getOpenFileName(self, '打开第二份结果', '', 'JSON (*.json)')
        if path:
            try:
                result = load_result(path)
                self.results = [self.results[0], result]
                self.display_results()
            except Exception as exc:
                self.show_error(exc)

    def report(self):
        path, _ = QFileDialog.getSaveFileName(self, '导出离线报告', 'SafeFlow-report.html', 'HTML (*.html)')
        if path:
            try:
                atomic_text(path, render_report(self.results))
                self.statusBar().showMessage('报告已导出')
            except Exception as exc:
                self.show_error(exc)

    def bundle(self):
        folder = QFileDialog.getExistingDirectory(self, '选择结果包保存位置')
        if folder:
            try:
                roots = [export_bundle(folder, r, self.calibrations) for r in self.results]
                self.statusBar().showMessage('已保存：' + '，'.join(str(p) for p in roots))
            except Exception as exc:
                self.show_error(exc)

    def toggle_heat(self, enabled):
        self.view.map_item.show_heat = enabled
        self.view.map_item.update()

    @Slot(str)
    def on_error(self, message):
        self.busy = self.live = False
        self.app_state = 'FAILED'
        self.update_controls()
        if self.closing:
            self.shutdown()
        else:
            self.show_error(message)

    def show_error(self, error):
        QMessageBox.warning(self, '无法完成操作', str(error))

    def update_controls(self):
        locked = self.busy or bool(self.results) or self.live
        # Keep labels enabled and readable; lock only operations that mutate inputs.
        for control in (self.tool, *self.tool_buttons, self.clear_people_button, self.population, self.seed,
                        self.strategy, self.timeout, self.generate_button):
            control.setEnabled(not locked)
        for control in (self.presets, self.preset_button, self.open_scene_button, self.save_scene_button):
            control.setEnabled(not self.busy)
        self.view.editable = not locked
        self.run_button.setEnabled(not self.busy or self.app_state == 'PAUSED')
        self.pause_button.setEnabled(self.app_state == 'RUNNING')
        self.step_button.setEnabled(not self.busy or self.app_state == 'PAUSED')
        self.cancel_button.setEnabled(self.busy)
        self.reset_button.setEnabled(not self.busy or self.app_state == 'PAUSED')
        self.compare_button.setEnabled(not self.busy)
        self.open_result_button.setEnabled(not self.busy)
        self.second_button.setEnabled(not self.busy and bool(self.results))
        self.report_button.setEnabled(not self.busy and bool(self.results))
        self.bundle_button.setEnabled(not self.busy and bool(self.results))
        self.scene_label.setText(f'当前场景：{self.scene_data.name} · {self.scene_data.width}×{self.scene_data.height} 格 · {len(self.scene_data.exits)} 个出口 · {len(self.scene_data.agents)} 人')
        if self.app_state == 'READY' and not self.results:
            self._set_stage('就绪', 'ready')
            self.table.setRowCount(1)
            self._fill_table_row(0, [
                'AB'[self.strategy.currentIndex()],
                '就绪', '0.0%', str(len(self.scene_data.agents)),
                '—', '—', '—', '—',
            ])
        elif self.app_state == 'PREPARING':
            self._set_stage('准备中', 'warning')
        elif self.app_state == 'COMPARING':
            self._set_stage('对比运行', 'running')
        elif self.app_state == 'RESULT' and not self.results:
            self._set_stage('已取消', 'warning')
        elif self.app_state == 'FAILED':
            self._set_stage('运行异常', 'error')
        state_cn = {
            'READY': '就绪', 'PREPARING': '准备中', 'RUNNING': '运行中',
            'PAUSED': '已暂停', 'COMPARING': 'A/B 对比中',
            'COMPLETED': '已完成', 'RESULT': '已结束', 'FAILED': '失败',
        }.get(self.app_state, self.app_state)
        self.statusBar().showMessage(f'{state_cn} · {self.scene_data.width}×{self.scene_data.height} 格 · {len(self.scene_data.agents)} 人')

    def closeEvent(self, event):
        if self.closing and not self.thread.isRunning():
            event.accept()
            return
        if not self.confirm_discard():
            event.ignore()
            return
        event.ignore()
        self.closing = True
        self.setEnabled(False)
        if self.busy:
            self.cancel()
        else:
            self.shutdown()

    def shutdown(self):
        self.thread.finished.connect(self.close)
        self.thread.quit()


def main():
    import sys
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName('SafeFlow')
    app.setOrganizationName('SmartEvac')
    window = MainWindow()
    window.show()
    return app.exec()
