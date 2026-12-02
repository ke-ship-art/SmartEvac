"""Member B acceptance tests against the real engine and frozen A artifacts."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from dataclasses import replace
from pathlib import Path
import json
import time
import pytest
pytest.importorskip('PySide6')
pytest.importorskip('pyqtgraph')
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from safeflow import run_headless
from safeflow.application.scenarios import verification_scene, room
from safeflow.application.editing import paint_cell
from safeflow.storage.files import load_scenario, save_scenario, load_result, export_bundle
from safeflow.storage.models import ExitCloseEvent
from safeflow.reporting.html import render_report, paired_compatible
from safeflow.ui.main_window import MainWindow


@pytest.fixture(scope='session')
def app():
    return QApplication.instance() or QApplication([])


def until(predicate, timeout=10):
    end = time.monotonic()+timeout
    while not predicate() and time.monotonic()<end:
        QCoreApplication.processEvents()
        time.sleep(.005)
    assert predicate(), '后台任务未在规定时间完成'


def close_window(w):
    w.dirty = False
    w.close()
    until(lambda:not w.thread.isRunning())
    w.deleteLater()
    QCoreApplication.sendPostedEvents(w, QEvent.Type.DeferredDelete)


@pytest.fixture
def window(app):
    w = MainWindow()
    w.replace_scene(verification_scene())
    w.show()
    yield w
    close_window(w)


def test_roundtrip_and_failed_load_preserves_file(tmp_path):
    p = tmp_path/'中文场景.json'
    scene = verification_scene()
    save_scenario(p, scene)
    assert load_scenario(p) == scene
    with pytest.raises(Exception):
        save_scenario(p, replace(scene,width=80))
    assert load_scenario(p) == scene


def test_editor_boundary_and_occupied_cells():
    with pytest.raises(ValueError): paint_cell(verification_scene(),1,3,'wall')
    with pytest.raises(ValueError): paint_cell(room(),4,4,'exit')
    with pytest.raises(ValueError): paint_cell(room(),0,0,'exit')
    scene = replace(room(), events=(ExitCloseEvent('c','e1',4),))
    edited = paint_cell(scene,10,10,'wall')
    assert edited.grid[10][10] == 1 and edited.events == ()
    assert scene.grid[10][10] == 0


def test_bundle_integrity_and_html_escape(tmp_path):
    result = run_headless(replace(verification_scene(), name='<script>alert(1)</script>'))
    root = export_bundle(tmp_path,result)
    assert load_result(root/'result.json').logical_digest == result.logical_digest
    manifest = json.loads((root/'manifest.json').read_text(encoding='utf-8'))
    assert all((root/n).is_file() for n in manifest['files'])
    html = (root/'report.html').read_text(encoding='utf-8')
    assert '<script>alert' not in html and '&lt;script&gt;' in html
    assert '<polyline' in html and '未作现实人群标定' in html
    with pytest.raises(FileExistsError): export_bundle(tmp_path,result)


def test_history_from_member_a():
    root = Path(__file__).resolve().parents[1]/'scenarios'/'paired'
    results = [load_result(root/f'result-{s}.json') for s in ('A','B')]
    assert paired_compatible(results)
    assert '同一场景' in render_report(results)


def test_pause_step_resume_result_and_reset(window):
    window.begin(False)
    until(lambda:window.app_state == 'PAUSED')
    QTest.qWait(100)
    assert window.snapshot.step_index == 0
    window.step()
    until(lambda:window.snapshot.step_index == 1)
    window.speed_requested.emit(30.)
    window.run()
    until(lambda:bool(window.results))
    assert window.results[0].metrics.t100_s == 1
    assert window.table.rowCount() == 1
    window.reset()
    assert not window.results and window.scene_data == verification_scene()


def test_reset_while_paused_restores_initial_people(window):
    window.begin(False)
    until(lambda:window.app_state == 'PAUSED')
    window.step()
    until(lambda:window.snapshot.step_index == 1)
    window.reset()
    until(lambda:window.app_state == 'READY')
    assert window.snapshot is None and not window.results


def test_comparison_uses_frozen_input_and_true_engine(window):
    window.compare()
    until(lambda:not window.busy, timeout=20)
    assert len(window.results) == 2
    assert paired_compatible(window.results)
    assert all(r.metrics.t100_s == 1 for r in window.results)
    assert window.table.rowCount() == 2


def test_cancel_keeps_partial_result(window):
    window.begin(False)
    until(lambda:window.app_state == 'PAUSED')
    window.cancel()
    until(lambda:bool(window.results))
    assert window.results[0].status == 'cancelled'
    assert window.results[0].metrics.remaining_count == 1


def test_close_running_window_releases_worker(window):
    window.begin(True)
    until(lambda:window.app_state == 'RUNNING')
    window.close()
    until(lambda:not window.thread.isRunning())
    assert window.results[0].status == 'cancelled'


def test_calibration_evidence_is_exported(tmp_path):
    from safeflow.application.desktop_worker import prepare_config
    from safeflow.storage.models import SimulationConfig
    evidence = {}
    scene = verification_scene()
    config = prepare_config(scene, SimulationConfig(strategy='B'), evidence)
    result = run_headless(scene, config)
    root = export_bundle(tmp_path, result, evidence)
    calibration = json.loads((root/'calibrations.json').read_text(encoding='utf-8'))
    assert calibration['1']['calibration_id'] == config.strategy_params.service_rates[0].calibration_id
    assert calibration['1']['exit_events']


def test_visible_person_position_and_pixels_change_on_step(window):
    window.begin(False)
    until(lambda:window.app_state == 'PAUSED')
    QTest.qWait(160)
    before = window.view.grab().toImage()
    initial = window.snapshot.active_positions[0]
    window.step()
    until(lambda:window.snapshot.step_index == 1)
    current = window.snapshot.active_positions[0]
    until(lambda: not window.view.animation.isActive())
    assert (initial.x,initial.y) != (current.x,current.y)
    assert window.view.map_item.render_positions[current.agent_id] == pytest.approx((current.x,current.y))
    assert before != window.view.grab().toImage()


def test_comparison_publishes_moving_people_for_both_strategies(window):
    positions, phases = {}, []
    window.worker.phase.connect(lambda strategy,_: phases.append(strategy))
    window.worker.snapshot.connect(lambda s:positions.setdefault(s.run_id,set()).add(
        tuple((a.agent_id,a.x,a.y) for a in s.active_positions)))
    window.compare()
    until(lambda:not window.busy)
    assert phases == ['A','B']
    assert len(positions) == 2 and all(len(frames)>=4 for frames in positions.values())


def test_comparison_can_pause_and_reset(window):
    window.compare()
    until(lambda:window.app_state == 'RUNNING')
    window.pause()
    until(lambda:window.app_state == 'PAUSED')
    step = window.snapshot.step_index
    QTest.qWait(100)
    assert window.snapshot.step_index == step
    window.reset()
    until(lambda:window.app_state == 'READY')
    assert not window.results and window.snapshot is None


def test_left_text_remains_dark_under_dark_system_palette(app):
    from PySide6.QtGui import QPalette, QColor
    from PySide6.QtWidgets import QLabel
    old = app.palette()
    dark = QPalette(old)
    dark.setColor(QPalette.ColorRole.WindowText,QColor('white'))
    dark.setColor(QPalette.ColorRole.Text,QColor('white'))
    app.setPalette(dark)
    w = MainWindow()
    try:
        w.show(); QTest.qWait(20)
        labels = w.edit_panel.findChildren(QLabel)
        assert labels
        assert all(label.palette().color(QPalette.ColorRole.WindowText).lightness() < 150 for label in labels)
        w.edit_panel.setEnabled(False); QTest.qWait(20)
        assert all(label.palette().color(QPalette.ColorGroup.Disabled,QPalette.ColorRole.WindowText).lightness() < 180 for label in labels)
    finally:
        close_window(w)
        app.setPalette(old)


def test_preset_selection_immediately_changes_map(window):
    layouts = []
    for index, expected in [(0,'classroom'),(1,'auditorium'),(2,'bottleneck-1'),(3,'room')]:
        window.presets.setCurrentIndex(index)
        QTest.qWait(30)
        assert window.scene_data.scenario_id == expected
        assert window.view.map_item.scene_data == window.scene_data
        assert window.scene_data.name in window.scene_label.text()
        layouts.append(window.scene_data.grid)
    assert len(set(layouts)) == 4


def test_cancel_preset_change_keeps_selection_and_map(window, monkeypatch):
    window.presets.setCurrentIndex(0)
    original = window.scene_data
    window.dirty = True
    monkeypatch.setattr(window,'confirm_discard', lambda:False)
    window.presets.setCurrentIndex(1)
    assert window.presets.currentIndex() == 0
    assert window.scene_data == original
    assert window.view.map_item.scene_data == original


def test_labels_stay_enabled_and_live_stats_visible_while_running(window):
    from PySide6.QtWidgets import QLabel
    window.begin(False)
    until(lambda:window.app_state == 'PAUSED')
    assert all(label.isEnabled() for label in window.edit_panel.findChildren(QLabel))
    assert window.settings.isEnabled() and not window.population.isEnabled()
    assert not window.presets.isEnabled()
    assert window.table.rowCount() == 1
    assert window.table.item(0,3).text() == '1'
    assert window.table.item(0,1).text() == '已暂停'


def test_presets_available_after_completed_run(window):
    window.speed_requested.emit(30.)
    window.begin(True)
    until(lambda:bool(window.results))
    assert window.presets.isEnabled()
    window.presets.setCurrentIndex(2)
    assert window.scene_data.scenario_id == 'bottleneck-1'
    assert not window.results and window.app_state == 'READY'


def test_direct_tool_buttons_switch_and_lock_cleanly(window):
    assert [b.text() for b in window.tool_buttons] == ['画墙', '擦除', '出口']
    assert window.tool_buttons[0].isChecked() and window.tool.currentIndex() == 0
    window.tool_buttons[2].click()
    assert window.tool.currentIndex() == 2 and window.tool_buttons[2].isChecked()
    window.tool.setCurrentIndex(1)
    assert window.tool_buttons[1].isChecked()
    window.begin(False)
    until(lambda: window.app_state == 'PAUSED')
    assert all(not b.isEnabled() for b in window.tool_buttons)


def test_compare_cancel_during_calibration_clears_running_stage(window):
    window.app_state = 'COMPARING'
    window._set_stage('对比运行', 'running')
    window.busy = True
    window.live = True
    window.on_comparison(())
    assert window.app_state == 'RESULT'
    assert window.status_label.text() == '已取消'
    assert window.status_label.property('stageKind') == 'warning'
    assert window.run_button.isEnabled() and window.compare_button.isEnabled()
