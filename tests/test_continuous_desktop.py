import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import time
from pathlib import Path
import pytest
pytest.importorskip('PySide6')
pytest.importorskip('jupedsim')
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from safeflow.ui.continuous_window import ContinuousWindow
from safeflow.ui.continuous_services import asset_root,read_result,paired,report_html,export_result

@pytest.fixture(scope='session')
def app():return QApplication.instance() or QApplication([])

def until(p,seconds=30):
    end=time.monotonic()+seconds
    while not p() and time.monotonic()<end:
        QTest.qWait(30)
        # QTest's C++ wait can retain the GIL. Let Python workers finish their
        # native handle cleanup, as the real QApplication event loop does.
        time.sleep(.005)
    assert p()

@pytest.fixture
def window(app,tmp_path):
    w=ContinuousWindow(tmp_path/'output');w.scenes.setCurrentIndex(3);w.policy.setCurrentIndex(0);w.mode.setCurrentIndex(1);w.show()
    yield w
    w.close();until(lambda:not w.retiring)
    from PySide6.QtCore import QCoreApplication,QEvent
    w.deleteLater()
    QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)

def test_live_metre_scene_step_cancel_and_diagnostics(window):
    window.diagnose.setChecked(True)
    until(lambda:window.last_frame is not None and window.last_frame.snapshot is not None)
    s=window.last_frame.snapshot
    assert window.map.data.width_m>0 and s.schema_version=='2.2'
    before=tuple((p.x_m,p.y_m) for p in s.active_positions)
    window.command('step')
    until(lambda:window.last_frame.snapshot.step_index>0)
    assert before!=tuple((p.x_m,p.y_m) for p in window.last_frame.snapshot.active_positions)
    window.cancel();until(lambda:bool(window.results))
    assert window.results[0].status=='cancelled'
    assert window.results[0].metrics.remaining_count==6

def test_history_pair_and_report_preserve_provenance(tmp_path):
    root=asset_root()/'scenarios/continuous/interface-check'
    results=[read_result(root/f'result-{name}.json') for name in ['A','B2']]
    assert paired(results)
    html=report_html(results)
    assert '初始分配和在线改道' in html and results[0].source_hash in html
    exported=export_result(tmp_path,results[0],root/'diagnostics-A')
    assert read_result(exported/'result.json').logical_digest==results[0].logical_digest
    assert (exported/'diagnostics/switch_events.csv').is_file()

def test_csv_diagnostics_preview(window):
    window.diag_dir=asset_root()/'scenarios/continuous/interface-check/diagnostics-B2'
    window.show_diagnostics()
    assert window.diag_table.rowCount()>0
    window.diag_type.setCurrentIndex(1)
    assert window.diag_table.columnCount()>0
    assert 'switch_events' in window.diag_info.text()

def test_presets_reset_generation_and_dimension(window):
    old=window.generation
    window.scenes.setCurrentIndex(4)
    until(lambda:window.last_frame is not None and window.last_frame.snapshot is not None)
    assert window.generation>old
    assert len(window.map.data.agents)==1


def test_verified_playback_prepares_and_preserves_real_result(window):
    window.mode.setCurrentIndex(0)
    window.speed.setCurrentText('10×')
    window.command('play')
    until(lambda:bool(window.results),seconds=45)
    assert window.results[0].metrics.t100_s==pytest.approx(7.22)
    assert window.results[0].metrics.remaining_count==0
    assert window.worker.trace is not None
    bundled=asset_root()/'scenarios/continuous/playback'/window.worker.folder.name
    assert any((path/'manifest.json').is_file() for path in (window.worker.folder,bundled))


def test_overview_keeps_map_and_results_visible(window):
    until(lambda:window.last_frame is not None and window.last_frame.snapshot is not None)
    assert window.view.isVisible() and window.plot.isVisible()
    assert window.kpis['remaining'].text()=='6'
    assert window.exit_table.rowCount()==2
    window.tabs.setCurrentIndex(1)
    assert window.view.isVisible() and window.diag_plot.isVisible()


def test_continuous_comparison_freezes_inputs_and_runs_both_policies(window):
    window.mode.setCurrentIndex(0)
    window.speed.setCurrentText('10×')
    window.start_comparison()
    assert not window.scenes.isEnabled()
    until(lambda:len(window.results)==2,seconds=50)
    assert [r.config.exit_policy for r in window.results]==['nearest','B-v2']
    assert paired(window.results)
    assert window.stats.rowCount()==2 and window.scenes.isEnabled()


def test_exit_closure_and_reaction_indicators(window):
    window.scenes.setCurrentIndex(5)
    until(lambda:window.last_frame is not None and window.last_frame.snapshot is not None)
    assert '反应等待 6 人' in window.event_label.text()
    window.scenes.setCurrentIndex(6);window.speed.setCurrentText('10×');window.command('play')
    until(lambda:window.last_frame is not None and window.last_frame.snapshot is not None and
          window.last_frame.snapshot.time_s>=1.3,seconds=25)
    assert '左门' not in window.map.opened
    assert '已关闭' in window.event_label.text() or '实际' in window.event_label.text()


@pytest.mark.parametrize('scene_index',range(10))
def test_switch_then_start_advances_new_scene(window,scene_index):
    window.policy.setCurrentIndex(1)
    window.scenes.setCurrentIndex(scene_index)
    expected=window.scene_files[scene_index]
    window.command('play')
    until(lambda:window.last_frame is not None and (window.last_frame.error or
          window.last_frame.snapshot is not None and window.last_frame.snapshot.time_s>0),seconds=40)
    assert not window.last_frame.error
    assert window.map.data.scenario_id==__import__('json').loads(window.scene_path().read_text(encoding='utf8'))['scenario_id']
    assert window.last_frame.snapshot.time_s>0,expected


def test_cancel_then_start_creates_fresh_worker(window):
    until(lambda:window.last_frame is not None and window.last_frame.snapshot is not None)
    window.command('step')
    until(lambda:window.last_frame.snapshot.step_index>0)
    window.cancel()
    old=window.generation
    window.command('play')
    until(lambda:window.last_frame is not None and window.last_frame.snapshot is not None and window.last_frame.snapshot.time_s>0)
    assert window.generation>old


def test_mixed_scene_uses_own_calibration_for_comparison(window):
    from safeflow.ui.continuous_window import load_inputs
    from safeflow.continuous.engine import validate
    window.scenes.setCurrentIndex(7)
    scene,config=load_inputs(window.scene_path(),window.config_path,'B-v2')
    validate(scene,config)
    assert len({(a.desired_speed_m_s,a.radius_m) for a in scene.agents})>1


def test_live_numerics_use_an_independent_process(window):
    until(lambda:window.last_frame is not None and window.last_frame.snapshot is not None)
    assert window.worker.process.pid!=os.getpid()
    window.command('step')
    until(lambda:window.last_frame.snapshot.step_index>0)


def test_paused_step_refreshes_monitor_without_waiting_for_another_frame(window):
    until(lambda:window.last_frame is not None and window.last_frame.snapshot is not None)
    window.command('step')
    until(lambda:window.last_frame.snapshot.step_index>0)
    assert window.kpis['time'].text()==f'{window.last_frame.snapshot.time_s:.2f}'
