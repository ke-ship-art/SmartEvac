from dataclasses import replace
from pathlib import Path
from PySide6.QtCore import Qt, QThread, Signal, QTimer, Slot, QSignalBlocker
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QMainWindow, QWidget, QHBoxLayout, QVBoxLayout,
    QPushButton, QLabel, QComboBox, QSpinBox, QCheckBox, QFileDialog, QMessageBox,
    QSplitter, QTableWidget, QTableWidgetItem, QHeaderView, QGroupBox, QFormLayout, QScrollArea)
import pyqtgraph as pg
from ..storage.files import load_scenario, save_scenario, load_result, save_result, export_bundle, atomic_text
from ..storage.models import SimulationConfig
from .. import validate_scenario
from ..core.generation import generate_population
from ..application.scenarios import classroom, auditorium, bottleneck, room
from ..application.editing import paint_cell
from ..application.desktop_worker import SimulationWorker
from ..reporting.html import render_report, number, paired_compatible, STATUS
from .canvas import MapView


class MainWindow(QMainWindow):
    start_requested = Signal(object, object, bool)
    play_requested = Signal(bool)
    step_requested = Signal()
    cancel_requested = Signal()
    speed_requested = Signal(float)
    compare_requested = Signal(object, object)

    def __init__(self, open_continuous=None):
        super().__init__()
        from PySide6.QtWidgets import QApplication
        from .fonts import ensure_font
        ensure_font(QApplication.instance())
        self.setWindowTitle('SafeFlow · 人群疏散仿真 · 清晰交互版 R3')
        self.resize(1380, 920)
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
        self._build()
        if open_continuous is not None:
            self.button(self.edit_panel.layout(), '在连续工作台打开',
                        lambda: self.send_to_continuous(open_continuous))
        self._preset_index = 0
        self.presets.currentIndexChanged.connect(self.select_preset)
        self.view.set_map(self.scene_data, fit=True)
        self.update_controls()
        QTimer.singleShot(0, lambda:self.view.fitInView(self.view.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio))

    def button(self, layout, text, callback):
        b = QPushButton(text)
        b.clicked.connect(callback)
        layout.addWidget(b)
        return b

    def send_to_continuous(self, callback):
        try:
            callback(self.scene_data)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            QMessageBox.warning(self, '无法打开连续场景', str(exc))

    def _build(self):
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        title = QLabel('SafeFlow  /  场景设计与策略实验')
        title.setStyleSheet('font-size:22px;font-weight:600;padding:8px;color:#17243b')
        outer.addWidget(title)
        hint = QLabel('教学与算法比较工具 · 四邻域保守同步模型 · 未作真实建筑安全标定')
        hint.setStyleSheet('color:#334155;padding:0 8px 10px')
        outer.addWidget(hint)
        self.edit_panel = QWidget()
        tools = QVBoxLayout(self.edit_panel)
        tools.addWidget(QLabel('场景与编辑'))
        self.presets = QComboBox()
        self.presets.addItems(['教室', '报告厅', '窄通道', '空白房间'])
        self.presets.setPlaceholderText('当前为导入场景')
        tools.addWidget(self.presets)
        self.preset_button = self.button(tools, '重新加载当前预设', self.preset)
        self.open_scene_button = self.button(tools, '打开场景 JSON', self.open_scene)
        self.save_scene_button = self.button(tools, '保存场景', self.save_scene)
        tools.addWidget(QLabel('绘图工具'))
        self.tool = QComboBox()
        self.tool.addItems(['画墙', '擦除', '出口'])
        tools.addWidget(self.tool)
        help_label = QLabel('左键绘制 / 拖动涂画\n滚轮缩放 / 中键平移\n出口绘于边界，连续格自动合并\n改图会清除原有关闭事件')
        help_label.setWordWrap(True)
        tools.addWidget(help_label)
        self.clear_people_button = self.button(tools, '清空人员', self.clear_people)
        tools.addStretch()
        self.view = MapView()
        self.view.edit.connect(self.paint)
        params = QWidget()
        form = QVBoxLayout(params)
        self.settings = QGroupBox('运行参数')
        grid = QFormLayout(self.settings)
        self.population = QSpinBox(); self.population.setRange(1, 300); self.population.setValue(200)
        self.seed = QSpinBox(); self.seed.setRange(0, 2147483647)
        self.strategy = QComboBox(); self.strategy.addItems(['A 静态最短路', 'B 拥堵感知'])
        self.timeout = QSpinBox(); self.timeout.setRange(10, 3600); self.timeout.setValue(600); self.timeout.setSuffix(' 秒')
        grid.addRow('人数', self.population); grid.addRow('随机种子', self.seed)
        grid.addRow('策略', self.strategy); grid.addRow('最长仿真时间', self.timeout)
        self.generate_button = QPushButton('生成人员'); grid.addRow(self.generate_button)
        self.generate_button.clicked.connect(self.generate)
        form.addWidget(self.settings)
        self.heat = QCheckBox('显示密度热力图'); self.heat.toggled.connect(self.toggle_heat); form.addWidget(self.heat)
        form.addWidget(QLabel('密度色阶 0—4 人/m²\n蓝色低 · 红色高，仅为模型显示'))
        self.speed = QComboBox(); self.speed.addItems(['0.5×', '1×', '2×', '4×', '10×', '30×'])
        self.speed.setCurrentIndex(1)
        self.speed.currentIndexChanged.connect(lambda:self.speed_requested.emit(float(self.speed.currentText()[:-1])))
        form.addWidget(QLabel('播放速度')); form.addWidget(self.speed)
        self.compare_button = self.button(form, '播放 A/B 疏散对比', self.compare)
        form.addWidget(QLabel('依次播放策略 A 和 B，可暂停或单步。'))
        self.open_result_button = self.button(form, '打开历史结果 JSON', self.open_history)
        self.second_button = self.button(form, '加载另一个结果作对照', self.open_second)
        self.report_button = self.button(form, '导出离线 HTML 报告', self.report)
        self.bundle_button = self.button(form, '保存完整结果包', self.bundle)
        form.addStretch()
        top = QSplitter()
        param_scroll = QScrollArea()
        param_scroll.setWidgetResizable(True)
        param_scroll.setWidget(params)
        param_scroll.setMinimumWidth(245)
        top.addWidget(self.edit_panel); top.addWidget(self.view); top.addWidget(param_scroll)
        top.setSizes([190, 850, 270])
        outer.addWidget(top, 5)
        controls = QHBoxLayout()
        self.run_button = self.button(controls, '运行', self.run)
        self.pause_button = self.button(controls, '暂停', self.pause)
        self.step_button = self.button(controls, '单步', self.step)
        self.cancel_button = self.button(controls, '取消', self.cancel)
        self.reset_button = self.button(controls, '重置', self.reset)
        self.fit_button = self.button(controls, '适应窗口', lambda:self.view.fitInView(self.view.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio))
        self.phase_label = QLabel('实时动画 · 蓝 / 橙圆点为不同出口的人员')
        self.scene_label = QLabel()
        outer.addWidget(self.scene_label)
        outer.addWidget(self.phase_label)
        self.status_label = QLabel('就绪'); controls.addWidget(self.status_label, 1)
        outer.addLayout(controls)
        pg.setConfigOptions(antialias=True, foreground='#17243b')
        self.plot = pg.PlotWidget(background='w')
        self.plot.setMinimumHeight(160)
        self.plot.setLabel('bottom', '仿真时间', units='s'); self.plot.setLabel('left', '累计离场人数')
        self.plot.addLegend(); self.plot.showGrid(x=True, y=True, alpha=.15)
        for name in ('left','bottom'):
            axis = self.plot.getAxis(name)
            axis.setTextPen('#17243b'); axis.setPen('#334155')
            axis.label.setDefaultTextColor(QColor('#17243b'))
        self.curve = self.plot.plot([], [], pen=pg.mkPen('#2463eb', width=2), name='当前运行')
        outer.addWidget(self.plot, 2)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(['策略', '状态', '完成率', '剩余人数', 'T95 秒', 'T100 秒', '等待 秒', '最大密度 人/m²'])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setMaximumHeight(125)
        outer.addWidget(self.table)
        from .theme import apply_light_theme
        apply_light_theme(self)
        self.statusBar().showMessage('就绪：可编辑地图，或直接运行示例。')

    def config(self):
        return SimulationConfig(strategy='AB'[self.strategy.currentIndex()],
            motion_seed=self.seed.value(), max_steps=self.timeout.value()*4)

    def confirm_discard(self):
        return not self.dirty or QMessageBox.question(self, '未保存场景', '场景尚未保存，继续会放弃当前修改。是否继续？') == QMessageBox.StandardButton.Yes

    def replace_scene(self, scene, dirty=False):
        self.scene_data, self.snapshot, self.results = scene, None, []
        self.dirty, self.run_id, self.live = dirty, None, False
        self.app_state = 'READY'
        self.phase_label.setText('实时动画 · 蓝 / 橙圆点为不同出口的人员')
        self.calibrations = {}
        preset_ids = ['classroom','auditorium','bottleneck-1','room']
        self._preset_index = preset_ids.index(scene.scenario_id) if scene.scenario_id in preset_ids else -1
        with QSignalBlocker(self.presets):
            self.presets.setCurrentIndex(self._preset_index)
        self.table.setRowCount(0); self.clear_plot()
        self.view.set_map(scene, fit=True)
        self.update_controls()

    def clear_plot(self):
        self.plot.clear()
        self.curve = self.plot.plot([], [], pen=pg.mkPen('#2463eb', width=2), name='当前运行')
        self.times, self.counts = [], []

    def preset(self):
        if self.busy: return False
        if self.presets.currentIndex() < 0: return False
        if not self.confirm_discard(): return False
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
        if not self.confirm_discard(): return
        path,_ = QFileDialog.getOpenFileName(self, '打开场景', '', 'JSON (*.json)')
        if path:
            try: self.replace_scene(load_scenario(path))
            except Exception as exc: self.show_error(exc)

    def save_scene(self):
        path,_ = QFileDialog.getSaveFileName(self, '保存场景', 'scenario.json', 'JSON (*.json)')
        if path:
            try:
                save_scenario(path, self.scene_data); self.dirty = False
                self.statusBar().showMessage('场景已保存')
            except Exception as exc: self.show_error(exc)

    def paint(self, x, y):
        if self.busy or self.live or self.results: return
        try:
            scene = paint_cell(self.scene_data, x, y, ['wall','erase','exit'][self.tool.currentIndex()])
            if scene is not self.scene_data:
                self.scene_data, self.dirty = scene, True
                self.view.set_map(scene)
        except ValueError as exc: self.statusBar().showMessage(str(exc), 4000)

    def clear_people(self):
        self.replace_scene(replace(self.scene_data, agents=()), True)

    def generate(self):
        try:
            scene = generate_population(self.scene_data, self.population.value(), self.seed.value())
            self.replace_scene(scene, True)
        except Exception as exc: self.show_error(exc)

    def begin(self, play):
        try:
            validate_scenario(self.scene_data, for_run=True).require_valid()
            self.results = []; self.table.setRowCount(0); self.clear_plot()
            self.busy, self.live, self.run_id = True, True, None
            self.app_state = 'PREPARING'; self.update_controls()
            self.start_requested.emit(self.scene_data, self.config(), play)
        except Exception as exc: self.show_error(exc)

    def run(self):
        if self.live:
            self.play_requested.emit(True)
        else: self.begin(True)

    def pause(self):
        self.pause_button.setEnabled(False)
        self.play_requested.emit(False)

    def step(self):
        if not self.live:
            self.begin(False)
            self.step_requested.emit()
        else: self.step_requested.emit()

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
            self.results = []; self.table.setRowCount(0); self.clear_plot()
            self.snapshot, self.run_id = None, None
            self.busy, self.live = True, True
            self.app_state = 'COMPARING'; self.update_controls()
            self.phase_label.setText('正在准备出口标定，随后依次播放策略 A 和 B…')
            self.compare_requested.emit(self.scene_data, self.config())
        except Exception as exc: self.show_error(exc)

    @Slot(str, str)
    def on_phase(self, strategy, run_id):
        self.current_strategy = strategy
        self.run_id, self.snapshot = run_id, None
        if not self.times:
            self.plot.removeItem(self.curve)
        self.times, self.counts = [], []
        self.curve = self.plot.plot([], [], pen=pg.mkPen(
            '#2463eb' if strategy == 'A' else '#da6a17', width=2), name=f'策略 {strategy}')
        self.phase_label.setText(f'正在播放策略 {strategy} · 圆点为行人 · 短线显示最近移动方向')
        self.view.set_map(self.scene_data)

    @Slot(object)
    def on_snapshot(self, snapshot):
        if self.run_id is None: self.run_id = snapshot.run_id
        if snapshot.run_id != self.run_id: return
        if self.snapshot and self.snapshot.run_id == snapshot.run_id and snapshot.step_index < self.snapshot.step_index: return
        self.snapshot = snapshot
        self.view.set_map(self.scene_data, snapshot)
        if not self.times or snapshot.time_s != self.times[-1]:
            self.times.append(snapshot.time_s); self.counts.append(snapshot.evacuated_count)
            self.curve.setData(self.times, self.counts)
        counts = '  '.join(f'{e}: {n}' for e,n in snapshot.exit_counts)
        self.status_label.setText(f'{snapshot.time_s:.2f} 秒 · 已离场 {snapshot.evacuated_count}/{len(self.scene_data.agents)} · {counts}')
        self.table.setRowCount(1)
        values = [self.current_strategy,
                  '已暂停' if self.app_state == 'PAUSED' else '运行中',
                  f'{snapshot.evacuated_count/len(self.scene_data.agents):.1%}',
                  str(len(snapshot.active_positions)), '计算中', '计算中', '结束后统计', '结束后统计']
        for column,value in enumerate(values):
            self.table.setItem(0,column,QTableWidgetItem(value))

    @Slot(str)
    def on_state(self, state):
        self.app_state = state
        if self.table.rowCount() and self.table.item(0,1):
            self.table.item(0,1).setText('已暂停' if state == 'PAUSED' else '运行中')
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
            if self.closing: self.shutdown()
            return
        self.results = [result]
        self.app_state = 'COMPLETED' if result.status == 'completed' else 'RESULT'
        self.display_results()
        if self.closing: self.shutdown()

    @Slot(object)
    def on_comparison(self, results):
        self.busy = self.live = False
        if self.reset_pending:
            self.reset_pending = False
            self.replace_scene(self.scene_data, self.dirty)
            if self.closing: self.shutdown()
            return
        self.results = list(results)
        self.app_state = 'RESULT'
        self.display_results()
        if self.closing: self.shutdown()

    def display_results(self):
        self.clear_plot()
        self.plot.removeItem(self.curve)
        self.phase_label.setText('运行结束 · 显示最终位置与时间平均密度 · 重置后可重新播放')
        self.table.setRowCount(len(self.results))
        for i,r in enumerate(self.results):
            m = r.metrics
            values = [r.config.strategy, STATUS.get(r.status,r.status), f'{m.completion_rate:.1%}',
                      str(m.remaining_count), number(m.t95_s), number(m.t100_s),
                      number(m.mean_blocked_wait_s), number(m.max_local_density_per_m2)]
            for j,v in enumerate(values): self.table.setItem(i,j,QTableWidgetItem(v))
            self.plot.plot([p.time_s for p in r.series],[p.evacuated_count for p in r.series],
                pen=pg.mkPen(['#2463eb','#da6a17'][i%2],width=2),name=f'策略 {r.config.strategy}')
        if self.results:
            r = self.results[0]
            self.snapshot = r.final_snapshot
            self.view.set_map(r.scenario, r.final_snapshot, r.heatmap)
            text = f'{STATUS.get(r.status,r.status)} · 剩余 {r.metrics.remaining_count} 人 · {r.termination_reason or "全部离场"}'
            if len(self.results)>1: text += ' · ' + ('同输入配对结果' if paired_compatible(self.results) else '独立结果，未满足配对条件')
            self.status_label.setText(text)
        self.update_controls()

    def open_history(self):
        if not self.confirm_discard(): return
        path,_ = QFileDialog.getOpenFileName(self, '打开完整运行结果', '', 'JSON (*.json)')
        if path:
            try:
                result = load_result(path)
                self.replace_scene(result.scenario)
                self.results = [result]; self.app_state = 'RESULT'; self.display_results()
            except Exception as exc: self.show_error(exc)

    def open_second(self):
        path,_ = QFileDialog.getOpenFileName(self, '打开第二份结果', '', 'JSON (*.json)')
        if path:
            try:
                result = load_result(path)
                self.results = [self.results[0], result]; self.display_results()
            except Exception as exc: self.show_error(exc)

    def report(self):
        path,_ = QFileDialog.getSaveFileName(self, '导出离线报告', 'SafeFlow-report.html', 'HTML (*.html)')
        if path:
            try: atomic_text(path, render_report(self.results)); self.statusBar().showMessage('报告已导出')
            except Exception as exc: self.show_error(exc)

    def bundle(self):
        folder = QFileDialog.getExistingDirectory(self, '选择结果包保存位置')
        if folder:
            try:
                roots = [export_bundle(folder,r,self.calibrations) for r in self.results]
                self.statusBar().showMessage('已保存：' + '，'.join(str(p) for p in roots))
            except Exception as exc: self.show_error(exc)

    def toggle_heat(self, enabled):
        self.view.map_item.show_heat = enabled
        self.view.map_item.update()

    @Slot(str)
    def on_error(self, message):
        self.busy = self.live = False
        self.app_state = 'FAILED'
        self.update_controls()
        if self.closing: self.shutdown()
        else: self.show_error(message)

    def show_error(self, error):
        QMessageBox.warning(self, '无法完成操作', str(error))

    def update_controls(self):
        locked = self.busy or bool(self.results) or self.live
        # Keep labels enabled and readable; lock only operations that mutate inputs.
        for control in (self.tool,self.clear_people_button,self.population,self.seed,
                        self.strategy,self.timeout,self.generate_button):
            control.setEnabled(not locked)
        for control in (self.presets,self.preset_button,self.open_scene_button,self.save_scene_button):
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
        self.scene_label.setText(f'当前场景：{self.scene_data.name}  ·  {self.scene_data.width} × {self.scene_data.height} 格  ·  {len(self.scene_data.exits)} 个出口  ·  {len(self.scene_data.agents)} 人')
        if self.app_state == 'READY' and not self.results:
            self.table.setRowCount(1)
            values = ['AB'[self.strategy.currentIndex()], '就绪', '0.0%', str(len(self.scene_data.agents)),
                      '等待运行', '等待运行', '等待运行', '等待运行']
            for column,value in enumerate(values):
                self.table.setItem(0,column,QTableWidgetItem(value))
        self.statusBar().showMessage(f'状态 {self.app_state} · {self.scene_data.width}×{self.scene_data.height} 格 · {len(self.scene_data.agents)} 人')

    def closeEvent(self, event):
        if self.closing and not self.thread.isRunning():
            event.accept(); return
        if not self.confirm_discard(): event.ignore(); return
        event.ignore()
        self.closing = True
        self.setEnabled(False)
        if self.busy: self.cancel()
        else: self.shutdown()

    def shutdown(self):
        self.thread.finished.connect(self.close)
        self.thread.quit()


def main():
    import sys
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName('SafeFlow')
    app.setOrganizationName('SmartEvac')
    window = MainWindow()
    window.show()
    return app.exec()
