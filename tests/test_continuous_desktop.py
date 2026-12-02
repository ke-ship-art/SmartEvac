import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import time
from pathlib import Path
import pytest
pytest.importorskip('PySide6')
pytest.importorskip('jupedsim')
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication, QScrollArea, QStyle, QStyleOptionComboBox
from PySide6.QtTest import QTest
from safeflow.ui.continuous_window import ContinuousWindow, CURVE_TAB, DIAGNOSTICS_TAB, RESULTS_TAB
from safeflow.ui.continuous_services import (
    asset_root, checked_diagnostics, comparison_issues, completion_text, export_result, paired,
    read_result, report_html, write_diagnostics_manifest,
)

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


def click_replay_event(window,index,*,after=True):
    timeline=window.timeline
    point=timeline.event_position(index)
    if after:
        QTest.mouseClick(timeline,Qt.MouseButton.LeftButton,pos=point)
        return
    chosen=[]

    def trigger_before():
        menu=QApplication.activePopupWidget()
        if menu:
            actions=[action for action in menu.actions() if action.text().endswith(' · 事件前')]
            if actions:
                chosen.append(actions[0].text())
                actions[0].trigger()
            menu.close()

    QTimer.singleShot(0,trigger_before)
    event=QContextMenuEvent(QContextMenuEvent.Reason.Mouse,point,timeline.mapToGlobal(point))
    QApplication.sendEvent(timeline,event)
    assert chosen

@pytest.fixture
def window(app,tmp_path):
    w=ContinuousWindow(tmp_path/'output');w.scenes.setCurrentIndex(3);w.policy.setCurrentIndex(0);w.mode.setCurrentIndex(1);w.show()
    yield w
    w.unsaved_close_choice=lambda pending:'discard'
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
    until(lambda:window.active_record.diagnostics is not None)
    assert 'switch_events.csv' in checked_diagnostics(window.active_record.diagnostics,window.results[0])

def test_history_pair_and_report_preserve_provenance(tmp_path):
    root=asset_root()/'scenarios/continuous/interface-check'
    results=[read_result(root/f'result-{name}.json') for name in ['A','B2']]
    assert paired(results)
    html=report_html(results)
    assert '初始分配和在线改道' in html and results[0].source_hash in html
    with pytest.raises(ValueError,match='缺少运行清单'):
        export_result(tmp_path,results[0],root/'diagnostics-A')
    from shutil import copytree
    diagnostics=tmp_path/'diagnostics'
    copytree(root/'diagnostics-A',diagnostics)
    write_diagnostics_manifest(diagnostics,results[0])
    with pytest.raises(ValueError,match='不匹配'):
        export_result(tmp_path,results[1],diagnostics)
    exported=export_result(tmp_path,results[0],diagnostics)
    assert read_result(exported/'result.json').logical_digest==results[0].logical_digest
    assert (exported/'diagnostics/switch_events.csv').is_file()
    (diagnostics/'switch_events.csv').write_text('tampered',encoding='utf-8')
    with pytest.raises(ValueError,match='校验失败'):
        export_result(tmp_path/'other',results[0],diagnostics)
    assert not (tmp_path/'other').exists()

def test_csv_diagnostics_preview(window):
    assert '平移' not in window.view.toolTip()
    window.diag_dir=asset_root()/'scenarios/continuous/interface-check/diagnostics-B2'
    window.show_diagnostics()
    assert window.diag_table.rowCount()>0
    window.diag_type.setCurrentIndex(1)
    assert window.diag_table.columnCount()>0
    assert 'switch_events' in window.diag_info.text()
    idx_agent=window.diag_type.findData('agent_summary')
    assert idx_agent>=0
    window.diag_type.setCurrentIndex(idx_agent)
    x_range=window.diag_plot.getViewBox().viewRange()[0]
    assert x_range[0]<0<x_range[1]
    levels=window.diag_plot.getAxis('bottom')._tickLevels
    assert levels and (0,'0 次') in levels[0]
    idx_assign=window.diag_type.findData('assignment_series')
    assert idx_assign>=0
    window.diag_type.setCurrentIndex(idx_assign)
    assert window.diag_plot.getViewBox().state['limits']['xLimits'][0]==0
    assert window.diag_plot.getAxis('bottom')._tickLevels is None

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
    assert {window.exit_table.item(row,0).text() for row in range(2)}=={'左门','右门'}
    assert {exit.exit_id for exit in window.map.data.exits}=={'left','right'}
    assert window.exit_table.horizontalHeaderItem(2).text()=='场内分配'
    window.tabs.setCurrentIndex(DIAGNOSTICS_TAB)
    assert window.view.isVisible() and window.diag_empty.isVisible() and '没有已关联' in window.diag_empty.text()

@pytest.mark.parametrize('size',[(1180,760),(1380,850)])
def test_workbench_layout_fits_review_sizes(window,size):
    window.resize(*size)
    window.scenes.setCurrentIndex(window.scene_files.index('desktop-r5/three-exit-closure.json'))
    window.mode.setCurrentIndex(0)
    until(lambda:window.last_frame is not None and window.last_frame.duration_s is not None)
    window.tabs.setCurrentIndex(CURVE_TAB)
    assert (window.width(),window.height())==size
    assert [window.tabs.tabText(i) for i in range(window.tabs.count())]==['曲线','结果表','诊断']
    assert not window.findChildren(QScrollArea)
    assert not window.exit_table.verticalScrollBar().isVisible()
    assert window.exit_table.rowCount()==3 and window.exit_table.rowHeight(0)==28
    assert window.plot.height()>=240 and window.curve_message.isVisible()
    assert window.plot.viewRange()==[[0,60],[0,len(window.map.data.agents)]]
    assert window.plot.getAxis('bottom').labelText=='仿真时间（秒）'
    axis=window.plot.getAxis('left')
    for spacing,values in axis.tickValues(0,len(window.map.data.agents),window.plot.height()):
        assert all(label.isdigit() for label in axis.tickStrings(values,1,spacing))
    assert window.primary.isEnabled() and not window.pause_button.isEnabled() and not window.step_button.isEnabled()
    map_card=window.map_area.parentWidget()
    assert map_card.mapTo(window,map_card.rect().topLeft()).y()<=92
    assert [label.text() for label in window.parameter_labels if label.isVisible()]==['场景','策略','模式','速度']
    theoretical=min(window.map_area.available_view_width(),
                    window.view.height()*window.map.data.width_m/window.map.data.height_m)
    until(lambda:window.view.width()>=.95*theoretical)
    assert window.timeline.width()==window.map_area.width()
    assert window.centralWidget().rect().contains(window.status_progress.mapTo(window,window.status_progress.rect().bottomRight()))
    window.tabs.setCurrentIndex(RESULTS_TAB)
    assert window.pair_info.text()=='开始仿真后生成结果'
    for column in range(2,window.stats.columnCount()):
        item=window.stats.item(0,column)
        assert item.text()=='—' and item.textAlignment() & Qt.AlignmentFlag.AlignRight
    assert window.stats.isVisible() and window.stats.visualItemRect(item).bottom()<window.stats.viewport().height()
    assert window.stats.horizontalHeader().length()==window.stats.viewport().width()


def test_compact_toolbar_preserves_combo_values(window):
    window.resize(894,464)
    until(lambda:window.content_views.compact and window.view.isVisible())
    assert not any(label.isVisible() for label in window.parameter_labels)
    def value_fits(combo):
        option=QStyleOptionComboBox()
        combo.initStyleOption(option)
        available=combo.style().subControlRect(QStyle.ComplexControl.CC_ComboBox,option,
                                               QStyle.SubControl.SC_ComboBoxEditField,combo).width()
        return combo.isVisible() and available>=combo.fontMetrics().horizontalAdvance(combo.currentText())
    until(lambda:all(value_fits(combo) for combo in (window.scenes,window.policy,window.mode,window.speed)))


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
    assert '已生效' in window.event_label.text()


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
    until(lambda:any(record.result.status=='cancelled' for record in window.records.values()))
    assert window.last_frame.snapshot.run_id not in window.records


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


def test_history_never_starts_or_replaces_current_run(window):
    until(lambda:window.last_frame and window.last_frame.snapshot)
    worker,generation=window.worker,window.generation
    root=asset_root()/'scenarios/continuous/interface-check'
    record=window.load_history(root/'result-B2.json')
    assert window.settings_bar.isHidden() and 'B-v2' in window.history_label.text()
    window.command('play')
    QTest.qWait(120)
    assert window.worker is worker and window.generation==generation
    assert window.last_frame.snapshot.time_s==0 and window.map.snapshot==record.result.final_snapshot
    window.load_history(root/'result-B2.json')
    assert '重复' in window.status.text() and len(window.results)==1
    window.load_history(root/'result-A.json')
    assert paired(window.results)
    window.return_to_run()
    assert window.worker is worker and window.map.snapshot==window.last_frame.snapshot
    window.load_history(root/'result-B2.json')
    window.new_from_history()
    assert window.history_id is None and window.generation>generation
    assert window.map.data==record.result.scenario


def test_settings_apply_only_to_next_run(window):
    until(lambda:window.last_frame and window.last_frame.snapshot)
    window.command('step')
    until(lambda:window.last_frame.snapshot.step_index>0)
    before=window.generation
    window.scenes.setCurrentIndex(4)
    window.mode.setCurrentIndex(0)
    assert window.generation==before and len(window.map.data.agents)==6
    assert window.new_button.isVisible() and '待应用' in window.status.text()
    window.start_new()
    until(lambda:window.last_frame and window.last_frame.snapshot and window.last_frame.snapshot.time_s>0)
    assert window.generation>before and len(window.map.data.agents)==1
    until(lambda:any(record.result.status=='cancelled' for record in window.records.values()))


@pytest.mark.parametrize('mode',[0,1])
def test_write_failure_keeps_terminal_result_and_allows_export(window,tmp_path,monkeypatch,mode):
    blocked=tmp_path/'blocked'
    blocked.write_text('not a directory',encoding='utf-8')
    window.output=blocked
    window.mode.setCurrentIndex(mode)
    if mode==0:
        from dataclasses import replace
        window.custom=replace(window.active_settings[0],scenario_id='uncached-save-failure')
        window.reset()
    window.speed.setCurrentText('10×')
    window.start_new()
    until(lambda:window.active_record and bool(window.active_record.save_error))
    assert window.map.snapshot.status=='completed'
    assert window.kpis['remaining'].text()=='0' and window.kpis['t100'].text()=='7.22'
    assert window.save_as_button.isVisible() and window.retry_button.isVisible()
    if mode==1:
        blocked.unlink()
        window.retry_save()
        assert not window.active_record.save_error
        assert read_result(window.active_record.path).run_id==window.active_record.result.run_id
        return
    from PySide6.QtWidgets import QFileDialog
    monkeypatch.setattr(QFileDialog,'getExistingDirectory',lambda *_:str(tmp_path/'recovered'))
    window.export()
    until(lambda:window.file_job is None)
    assert read_result(window.active_record.path).run_id==window.active_record.result.run_id
    assert window.active_record.path.parent.parent==tmp_path/'recovered'


def test_closure_demo_jumps_and_switches_policies_at_same_time(window):
    window.resize(1180,760)
    window.start_closure_demo()
    window.speed.setCurrentText('10×')
    until(lambda:len(window.results)==2 and not window.pair_input)
    assert [r.metrics.t100_s for r in window.results]==pytest.approx([15.46,13.36])
    assert window.plot.isVisible() and not window.compact_summary.isVisible()
    assert 'A 15.46 秒' in window.curve_summary.text() and 'B-v2 快 2.10 秒' in window.curve_summary.text()
    assert window.timeline.isEnabled()
    click_replay_event(window,0)
    until(lambda:window.map.snapshot and window.map.snapshot.time_s==window.timeline.events[0].jump_s)
    closed=window.map.snapshot.time_s
    assert '左门' not in window.map.opened and '已生效' in window.event_label.text()
    assert not window.map_details.isVisible()
    assert len(window.timeline.events)==1
    table=window.exit_table
    until(lambda:window.event_label.geometry().top()>table.geometry().bottom())
    for key in ('out','remaining','t95','t100'):
        label=window.kpis[key]
        assert label.isVisible() and label.height()>=label.fontMetrics().height()
        assert label.width()>=label.fontMetrics().horizontalAdvance(label.text())
    assert table.viewport().rect().contains(table.visualItemRect(table.item(2,3)))
    assert [[table.item(row,col).text() for col in range(3)] for row in range(3)]==[
        ['上门','开放','15'],['右门','开放','5'],['左门','已关闭','0'],
    ]
    window.review_result_row(0,0)
    assert window.map.snapshot.time_s==closed and 'A · 最近出口' in window.history_label.text()
    a,b=window.results
    window.select_recent(window.recent.findData(b.run_id))
    assert window.map.snapshot.time_s==closed and window.map.snapshot.run_id==b.run_id
    window.select_recent(window.recent.findData(a.run_id))
    assert window.map.snapshot.time_s==closed and f'回看第 {closed:.2f} 秒' in window.stage.text()
    window.tabs.setCurrentIndex(RESULTS_TAB)
    assert window.stats.isVisible() and window.view.isVisible()
    window.tabs.setCurrentIndex(CURVE_TAB)
    until(lambda:window.plot.isVisible() and window.plot.getViewBox().height()>100)
    assert window.view.isVisible() and window.cursor.value()==closed
    until(lambda:window.plot.parentWidget().rect().contains(window.plot.geometry()))
    window.tabs.setCurrentIndex(DIAGNOSTICS_TAB)
    assert window.diag_empty.isVisible() and not window.plot.isVisible()
    assert window.view.isVisible() and window.compact_summary.isVisible() and window.map.snapshot.time_s==closed
    click_replay_event(window,0,after=False)
    assert '左门' in window.map.opened
    assert window.kpis['remaining'].text()!='0'
    click_replay_event(window,0)
    assert window.map.snapshot.time_s==closed and '左门' not in window.map.opened
    window.end_button.click()
    assert window.map.snapshot==a.final_snapshot
    window.select_recent(window.recent.findData(b.run_id))
    assert window.map.snapshot==b.final_snapshot
    window.select_recent(window.recent.findData(a.run_id))
    assert window.map.snapshot==a.final_snapshot
    window.resize(1650,800)
    window.tabs.setCurrentIndex(CURVE_TAB)
    until(lambda:window.curve_summary.isVisible())
    assert 'B-v2 快 2.10 秒' in window.curve_summary.text()
    assert window.curve_summary.wordWrap()
    assert window.curve_summary.height()>=window.curve_summary.heightForWidth(window.curve_summary.width())


def test_custom_exit_ids_are_not_translated_even_when_preset_id_is_reused(window):
    from dataclasses import replace
    from safeflow.continuous.models import ExitEvent
    from safeflow.ui.continuous_window import DEFAULT_CONFIG

    scene,_=window.inputs(DEFAULT_CONFIG.parent/'interface-check/scenario.json',DEFAULT_CONFIG,'nearest')
    custom=replace(scene,exits=tuple(replace(door,exit_id={'left':'right','right':'left'}[door.exit_id])
                                    for door in scene.exits),
                   events=(ExitEvent('close-right-wall','left',1.),))
    window.apply_scene(custom,policy='nearest',config=DEFAULT_CONFIG)
    until(lambda:window.map.data==custom and window.event_label.text().startswith('left关闭'))
    assert window.exit_table.item(0,0).text()=='right'
    assert window.exit_table.item(1,0).text()=='left'
    assert window.exit_table.item(1,0).toolTip()=='left · 右墙'
    assert '前往 left' in window.map_legend.toolTip()
    assert window.event_label.text().startswith('left关闭')


def test_four_exit_map_and_monitor_fit_at_standard_size(window):
    from dataclasses import replace
    from safeflow.continuous.models import Exit
    from safeflow.ui.continuous_window import CLOSURE_SCENE, DEFAULT_CONFIG

    window.resize(1180,760)
    scene,config=window.inputs(DEFAULT_CONFIG.parent/CLOSURE_SCENE,DEFAULT_CONFIG,'nearest')
    scene=replace(scene,scenario_id='four-exit-layout',exits=(*scene.exits,Exit('下门','bottom',2.,3.2)))
    window.mode.setCurrentIndex(0)
    window.apply_scene(scene,policy='nearest',config=config)
    table=window.exit_table
    until(lambda:table.rowCount()==4 and not window.map_area.fit_timer.isActive())
    until(lambda:table.viewport().rect().contains(table.visualItemRect(table.item(3,0))))
    assert not table.verticalScrollBar().isVisible()
    assert window.event_label.geometry().top()>table.geometry().bottom()
    view=window.view
    annotations=list(view.exit_annotations())
    assert {exit_id for exit_id,_,_ in annotations}=={door.exit_id for door in scene.exits}
    room=view.viewportTransform().mapRect(window.map.room_rect())
    assert all(not rect.intersects(room) for _,_,rect in annotations)
    assert not view.ruler.geometry().intersects(view.viewport().geometry())


@pytest.mark.parametrize('side',('top','bottom','left','right'))
def test_nearby_door_labels_stagger_without_moving_isolated_labels(side):
    from safeflow.ui.map_labels import layout_wall_labels

    points=[QPointF(along,250) if side in ('top','bottom') else QPointF(250,along) for along in (100,113,320)]
    labels=[(f'door-{i}',f'门 {i}',point,62) for i,point in enumerate(points)]
    viewport=QRectF(0,0,500,500)
    first,second,isolated=layout_wall_labels(side,reversed(labels),viewport,20,5)
    assert first.exit_id=='door-0' and second.exit_id=='door-1'
    assert not first.leader and not isolated.leader
    assert second.leader[0]==points[1] and second.rect.contains(second.leader[-1])
    assert not first.rect.intersects(second.rect)
    assert isolated.rect==next(layout_wall_labels(side,labels[-1:],viewport,20,5)).rect


def test_four_crowded_labels_have_separate_leaders():
    from itertools import combinations
    from safeflow.ui.map_labels import layout_wall_labels

    labels=[(f'door-{i}',f'门 {i}',QPointF(180+12*i,180),64) for i in range(4)]
    annotations=list(layout_wall_labels('top',labels,QRectF(0,0,400,300),20,5))
    assert all(not a.rect.intersects(b.rect) for a,b in combinations(annotations,2))
    assert not annotations[0].leader
    assert len({label.leader[1].x() for label in annotations[1:]})==3
    assert [label.leader[0] for label in annotations[1:]]==[entry[2] for entry in labels[1:]]


def test_adjacent_north_door_labels_fit_after_resizing_workbench(window):
    from dataclasses import replace
    from safeflow.continuous.models import Exit
    from safeflow.ui.continuous_window import CLOSURE_SCENE, DEFAULT_CONFIG

    scene,config=window.inputs(DEFAULT_CONFIG.parent/CLOSURE_SCENE,DEFAULT_CONFIG,'nearest')
    main,spare='北侧主出口','北侧备用出口'
    exits=tuple(replace(door,exit_id=main) if door.side=='top' else door for door in scene.exits)
    scene=replace(scene,scenario_id='adjacent-door-labels',exits=(*exits,Exit(spare,'top',7.75,8.95)))
    window.apply_scene(scene,policy='nearest',config=config)
    view=window.view
    for size in ((1180,760),(894,464),(1440,879),(1180,760)):
        window.resize(*size)
        until(lambda:window.map.data==scene and not window.map_area.fit_timer.isActive()
              and len(list(view.exit_label_layout()))==4)
        labels={label.exit_id:label for label in view.exit_label_layout()}
        assert not labels[main].rect.intersects(labels[spare].rect)
        assert {label.exit_id for label in labels.values() if label.leader}=={spare}
        if size[0]>=1180:
            assert (labels[main].text,labels[spare].text)==(main,spare)
        p1,p2=window.map.exit_segment(scene.exits[-1])
        assert labels[spare].leader[0]==view.viewportTransform().map((p1+p2)/2)
        room=view.viewportTransform().mapRect(window.map.room_rect())
        assert all(not label.rect.intersects(room) for label in labels.values())


def test_close_replay_markers_offer_both_events(app):
    from safeflow.ui.replay_timeline import ReplayEvent, ReplayTimeline

    events=(ReplayEvent('close','left','左门关闭 · 1.00 秒',1.,1.02,False,1.,1.02,True),
            ReplayEvent('open','left','左门重开 · 1.06 秒',1.06,1.08,True,1.06,1.08,True))
    slider=ReplayTimeline()
    slider.setRange(0,10000)
    slider.set_events(events)
    slider.resize(250,57)
    slider.show()
    requested=[]
    slider.event_requested.connect(lambda key,after:requested.append((key,after)))
    position=slider.event_position(0)+QPoint(8,0)

    def choose():
        menu=app.activePopupWidget()
        if menu:
            action=next((entry for entry in menu.actions() if entry.text()=='左门重开 · 1.06 秒 · 事件后'),None)
            if action:
                action.trigger()
            menu.close()

    QTimer.singleShot(0,choose)
    QTest.mouseClick(slider,Qt.MouseButton.LeftButton,pos=position)
    assert requested==[(1,True)]
    slider.close()


def test_research_history_and_failed_import_keep_views_consistent(window,tmp_path):
    from dataclasses import replace
    from safeflow.continuous import run_continuous_headless
    from safeflow.continuous.engine import logical_digest
    from safeflow.continuous.models import EventRecord
    from safeflow.storage.codec import dumps

    scene,config,_=window.active_settings
    result=run_continuous_headless(scene,replace(config,exit_policy='capacity-safe'))
    valid=tmp_path/'research.json'
    valid.write_text(dumps(result),encoding='utf-8')
    window.load_history(valid)
    assert window.history_id==result.run_id and window.map.snapshot==result.final_snapshot
    assert 'capacity-safe' in window.stats.item(0,0).text() and '仅供查看' in window.history_label.text()
    assert 'capacity-safe' in report_html([result])

    legacy=replace(result,schema_version='2.1',run_id='bad-event',
                   final_snapshot=replace(result.final_snapshot,run_id='bad-event'),
                   event_log=(EventRecord('missing',0.,0.,'applied'),))
    legacy=replace(legacy,logical_digest=logical_digest(legacy))
    invalid=tmp_path/'bad.json'
    invalid.write_text(dumps(legacy),encoding='utf-8')
    recent_count=window.recent.count()
    with pytest.raises(ValueError,match='事件缺少场景定义'):
        window.load_history(invalid)
    assert window.history_id==result.run_id and window.map.snapshot==result.final_snapshot
    assert window.recent.count()==recent_count and 'bad-event' not in window.records
    window.new_from_history()
    assert window.active_policy=='nearest' and window.map.data==scene


def test_presets_restore_calibration_after_history(window,monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    root=asset_root()/'scenarios/continuous'
    window.load_history(root/'interface-check/result-A.json')
    window.new_from_history()
    window.scenes.setCurrentIndex(0)
    window.policy.setCurrentIndex(0)
    assert window.active_policy=='B-v2' and len(window.map.data.agents)==200
    assert window.config_label.text()=='预设配置'
    config=root/'demo-config.json'
    monkeypatch.setattr(QFileDialog,'getOpenFileName',lambda *_:(str(config),'JSON'))
    window.open_config()
    assert window.config_label.text()=='导入配置' and str(config) in window.config_label.toolTip()
    window.restore_config_action.trigger()
    assert window.config_label.text()=='预设配置' and window.active_settings[1].strategy_params.service_rates


def test_export_waits_for_diagnostic_ack(window,tmp_path,monkeypatch):
    from threading import Event
    from PySide6.QtWidgets import QFileDialog
    from desktop_live import LiveWorker
    from safeflow.storage.codec import loads

    release=Event()
    send_frame=LiveWorker.send_frame
    def delay_ack(worker,frame):
        if frame.result and not frame.saving:
            release.wait(25)
        send_frame(worker,frame)
    monkeypatch.setattr(LiveWorker,'send_frame',delay_ack)
    target=tmp_path/'export'
    monkeypatch.setattr(QFileDialog,'getExistingDirectory',lambda *_:str(target))
    window.diagnose.setChecked(True)
    window.speed.setCurrentText('10×')
    window.command('play')
    try:
        until(lambda:window.active_record and window.active_record.saving)
        assert window.map.snapshot.status=='completed'
        assert not window.export_button.isEnabled() and window.result_only_action.isEnabled()
        window.export()
        assert not target.exists()
        window.result_only_action.trigger()
        until(lambda:window.file_job is None)
        run_id=window.active_record.result.run_id
        full=target/f'continuous_{run_id}'
        partial=target/f'continuous_{run_id}_result_only'
        assert not full.exists()
        manifest=loads((partial/'manifest.json').read_text(encoding='utf-8'))
        assert manifest['result_only'] and not manifest['full_diagnostics_included']
    finally:
        release.set()
    until(lambda:window.export_button.isEnabled() and window.active_record.diagnostics)
    window.export()
    until(lambda:window.file_job is None)
    manifest=loads((full/'manifest.json').read_text(encoding='utf-8'))
    assert not manifest['result_only'] and manifest['full_diagnostics_included']
    assert (partial/'result.json').is_file() and (full/'diagnostics'/'manifest.json').is_file()


def test_comparison_explains_mismatched_inputs_and_near_complete_percentage():
    from dataclasses import replace
    root=asset_root()/'scenarios/continuous/interface-check'
    a,b=(read_result(root/f'result-{name}.json') for name in ('A','B2'))
    changed=replace(b,config=replace(b.config,dt_s=.1),scenario=replace(b.scenario,agents=b.scenario.agents[:-1]))
    issues=comparison_issues((a,changed))
    assert '初始人群' in issues and any('dt_s' in issue for issue in issues)
    with pytest.raises(ValueError,match='无法对照'):
        report_html([a,changed])
    assert [completion_text(n,300) for n in (299,300)]==['99.7%','100%']


def test_close_can_keep_then_save_all_unsaved_runs(window,tmp_path,monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    blocked=tmp_path/'blocked'
    blocked.write_text('not a directory',encoding='utf-8')
    window.output=blocked
    window.mode.setCurrentIndex(0)
    window.speed.setCurrentText('10×')
    for _ in range(2):
        window.start_new()
        until(lambda:window.active_record and window.active_record.save_error)
    ids=set(window.records)
    assert len(ids)==2
    choices=iter(('stay','save'))
    def choose(pending):
        assert {record.result.run_id for record in pending}==ids
        return next(choices)
    monkeypatch.setattr(window,'unsaved_close_choice',choose)
    worker=window.worker
    window.close()
    assert window.isVisible() and not window.closing and window.worker is worker
    target=tmp_path/'recovered'
    monkeypatch.setattr(QFileDialog,'getExistingDirectory',lambda *_:str(target))
    window.close()
    until(lambda:not window.isVisible())
    assert {read_result(path).run_id for path in target.glob('*/result.json')}==ids


def test_close_recovers_unsaved_cancellation_before_discarding(window,tmp_path,monkeypatch):
    blocked=tmp_path/'blocked'
    blocked.write_text('not a directory',encoding='utf-8')
    window.output=blocked
    window.reset()
    window.command('step')
    until(lambda:window.last_frame and window.last_frame.snapshot and window.last_frame.snapshot.step_index)
    prompted=[]
    def choose(pending):
        prompted.extend(pending)
        return 'discard'
    monkeypatch.setattr(window,'unsaved_close_choice',choose)
    window.close()
    until(lambda:not window.isVisible())
    assert len(prompted)==1 and prompted[0].result.status=='cancelled'
    assert not prompted[0].path.exists()


def test_three_history_results_keep_each_comparison_and_export(window,tmp_path,monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    from safeflow.continuous import run_continuous_headless
    from safeflow.storage.codec import dumps

    root=asset_root()/'scenarios/continuous'
    runs=[]
    for policy in ('nearest','B-v1','B-v2'):
        scene,config=window.inputs(root/'interface-check/scenario.json',window.config_path,policy)
        result=run_continuous_headless(scene,config)
        path=tmp_path/f'{policy}.json'
        path.write_text(dumps(result),encoding='utf-8')
        runs.append(window.load_history(path).result)
    a,b,c=runs
    assert window.results==[b,c]
    window.select_recent(window.recent.findData(a.run_id))
    assert window.group_select.currentText().startswith(f'{a.scenario.name} · A / B-v1 · ')
    window.pair_select.activated.emit(1)
    assert window.visible_record().result==b and window.results==[a,b]
    report=tmp_path/'report.html'
    monkeypatch.setattr(QFileDialog,'getSaveFileName',lambda *_:(str(report),'HTML'))
    window.export_report()
    html=report.read_text(encoding='utf-8')
    assert a.run_id in html and b.run_id in html and c.run_id not in html
    index=next(i for i in range(1,window.group_select.count()) if ' · B-v1 / B-v2 · ' in window.group_select.itemText(i))
    window.group_select.activated.emit(index)
    assert window.visible_record().result==b and window.results==[b,c]


def test_replay_markers_jump_before_and_after_closing_and_reopening(window):
    window.scenes.setCurrentIndex(window.scene_files.index('exit-cycles-12.json'))
    window.policy.setCurrentIndex(1)
    window.mode.setCurrentIndex(0)
    window.speed.setCurrentText('10×')
    window.start_new()
    until(lambda:window.active_record and not window.active_record.saving)
    close=next(i for i,point in enumerate(window.timeline.events) if point.label.startswith('r 关闭'))
    click_replay_event(window,close)
    assert window.timeline.events[close].time_s==2.50 and window.map.snapshot.time_s==pytest.approx(2.52)
    click_replay_event(window,close,after=False)
    assert window.map.snapshot.time_s==pytest.approx(2.50) and 'r' in window.map.opened
    click_replay_event(window,close)
    assert window.map.snapshot.time_s==pytest.approx(2.52) and 'r' not in window.map.opened
    reopen=next(i for i,point in enumerate(window.timeline.events) if point.label.startswith('r 重开'))
    click_replay_event(window,reopen)
    assert window.timeline.events[reopen].reopens and 'r' in window.map.opened
    click_replay_event(window,reopen,after=False)
    assert window.map.snapshot.time_s==pytest.approx(4.) and 'r' not in window.map.opened
    click_replay_event(window,reopen)
    assert window.map.snapshot.time_s==pytest.approx(4.02) and 'r' in window.map.opened
    timeline=window.timeline
    x=round(timeline.position_x(100))
    QTest.mouseClick(timeline,Qt.MouseButton.LeftButton,pos=QPoint(x,timeline.TRACK_Y))
    assert window.map.snapshot.time_s==pytest.approx(1.0,abs=.03)


def test_replay_bundle_handoff_reopens_same_event_without_cache(window,tmp_path,monkeypatch):
    from dataclasses import replace
    from shutil import copytree
    from PySide6.QtWidgets import QFileDialog
    from demo_trajectory import generate_trajectory,trajectory_key
    from safeflow.continuous import run_continuous_headless
    from safeflow.storage.codec import dumps
    from safeflow.ui.continuous_window import DEFAULT_CONFIG,CLOSURE_SCENE

    artifacts=tmp_path/'sent'
    handoff=tmp_path/'received'
    handoff.mkdir()
    monkeypatch.setattr(QFileDialog,'getExistingDirectory',lambda *_:str(artifacts))
    exports=[]
    original_frames=[]
    for index,policy in enumerate(('nearest','B-v2')):
        scene,config=window.inputs(DEFAULT_CONFIG.parent/CLOSURE_SCENE,DEFAULT_CONFIG,policy)
        scene=replace(scene,scenario_id='portable-closure',name='交接验收场景')
        trace=generate_trajectory(scene,config,window.output/'cache'/trajectory_key(scene,config))
        source=tmp_path/f'source-{index}.json'
        source.write_text(dumps(trace.result),encoding='utf-8')
        window.load_history(source)
        click_replay_event(window,0)
        assert window.map.snapshot.time_s==pytest.approx(1.02) and '左门' not in window.map.opened
        original_frames.append((window.map.snapshot,window.map.opened))
        assert window.export_replay_action.isEnabled()
        window.export_replay_action.trigger()
        until(lambda:window.file_job is None)
        folder=artifacts/f'continuous_{trace.result.run_id}_replay'
        exports.append(copytree(folder,handoff/f'run-{index}')/'result.json')
        if index==0:
            window.export()
            until(lambda:window.file_job is None)
            plain=copytree(artifacts/f'continuous_{trace.result.run_id}',handoff/'plain')/'result.json'

    clean=ContinuousWindow(tmp_path/'clean')
    clean.show()
    try:
        clean.load_history(plain)
        assert not clean.timeline.isEnabled() and '未附时间轴轨迹' in clean.status.text()
        damaged=copytree(exports[0].parent,handoff/'damaged')
        (damaged/'replay.npz').unlink()
        clean.load_history(damaged/'result.json')
        assert not clean.timeline.isEnabled() and '轨迹校验失败' in clean.status.text()
        for path,frame in zip(exports,original_frames):
            record=clean.load_history(path)
            assert not (clean.output/'cache'/trajectory_key(record.result.scenario,record.result.config)).exists()
            assert (clean.map.snapshot,clean.map.opened)==frame
            assert clean.timeline.isEnabled() and clean.timeline.events[0].after_s==pytest.approx(1.02)
        for path,message in ((plain,'未附时间轴轨迹'),(damaged/'result.json','回放轨迹校验失败')):
            record=clean.load_history(path)
            assert path.resolve()==record.opened_path
            assert exports[0].resolve()==record.trajectory_path
            assert message in clean.status.text() and '来自本会话先前打开的文件' in clean.status.text()
            assert f'当前文件 · {path.resolve()}' in clean.status.toolTip()
            assert f'当前轨迹来源 · {exports[0].resolve()}' in clean.status.toolTip()
            assert clean.timeline.isEnabled() and (clean.map.snapshot,clean.map.opened)==original_frames[0]
        assert len(clean.results)==2 and clean.map.snapshot.time_s==pytest.approx(1.02)
        assert clean.group_select.currentText()=='交接验收场景 · A / B-v2'
        clean.pair_select.activated.emit(0)
        assert (clean.map.snapshot,clean.map.opened)==original_frames[0]
        click_replay_event(clean,0,after=False)
        assert '左门' in clean.map.opened
        for index,policy in enumerate(('nearest','B-v2')):
            scene,config=window.inputs(DEFAULT_CONFIG.parent/'interface-check/scenario.json',DEFAULT_CONFIG,policy)
            second=tmp_path/f'other-{index}.json'
            second.write_text(dumps(run_continuous_headless(scene,config)),encoding='utf-8')
            clean.load_history(second)
        assert {clean.group_select.itemText(i) for i in range(1,clean.group_select.count())}=={
            '交接验收场景 · A / B-v2',f'{scene.name} · A / B-v2',
        }
    finally:
        clean.close()
        until(lambda:not clean.retiring)


def test_comparison_replay_uses_shared_bookmark_and_adopts_only_verified_pair(window,tmp_path,monkeypatch):
    from dataclasses import replace
    from threading import Event
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    from demo_trajectory import generate_trajectory
    from safeflow.ui import continuous_window as workbench

    target=tmp_path/'shared'/'room handoff archive'
    paths={}
    for policy,bookmark in (('nearest',1.02),('B-v2',4.0)):
        scene,config=window.inputs(workbench.DEFAULT_CONFIG.parent/workbench.CLOSURE_SCENE,workbench.DEFAULT_CONFIG,policy)
        scene=replace(scene,scenario_id='bookmarked-closure')
        trace=generate_trajectory(scene,config,tmp_path/policy)
        folder=export_result(tmp_path/'separate',trace.result,trajectory=trace,start_time_s=bookmark)
        paths[policy]=folder/'result.json'

    window.load_history(paths['nearest'])
    window.load_history(paths['B-v2'])
    assert window.map.snapshot.time_s==pytest.approx(1.02)
    assert window.bookmark_button.text()=='A 保存 1.02 秒'
    window.build_bookmark_menu()
    window.bookmark_menu.actions()[1].trigger()
    assert window.map.snapshot.time_s==pytest.approx(4.0)
    assert window.bookmark_button.text()=='B-v2 保存 4.00 秒'
    window.pair_select.activated.emit(0)
    assert window.map.snapshot.time_s==pytest.approx(4.0)

    window.seek(1.02)
    monkeypatch.setattr(QFileDialog,'getExistingDirectory',lambda *_:str(target))
    assert window.export_comparison_action.isEnabled()
    window.export_comparison_action.trigger()
    assert window.file_progress.isVisible()
    until(lambda:window.file_job is None)
    package,=target.glob('*/comparison.json')
    window.seek(2.0)
    window.export_comparison_action.trigger()
    until(lambda:window.file_job is None)
    later,=set(target.glob('*/comparison.json'))-{package}
    window.export_comparison_action.trigger()
    until(lambda:window.file_job is None)
    same_time_copy,=set(target.glob('*/comparison.json'))-{package,later}
    assert later.read_bytes()==same_time_copy.read_bytes()

    clean=ContinuousWindow(tmp_path/'clean-shared')
    clean.resize(1180,760)
    clean.show()
    release=Event()
    warnings=[]
    try:
        clean.load_history(paths['B-v2'])
        clean.load_history(paths['nearest'])
        assert clean.map.snapshot.time_s==pytest.approx(1.02)
        assert clean.bookmark_button.text()=='A 保存 1.02 秒'
        before=clean.map.snapshot
        read=workbench.read_history_package

        def delayed_read(*args,**kwargs):
            assert release.wait(10)
            return read(*args,**kwargs)

        monkeypatch.setattr(workbench,'read_history_package',delayed_read)
        monkeypatch.setattr(QFileDialog,'getOpenFileName',lambda *_:(str(package),'JSON (*.json)'))
        monkeypatch.setattr(QMessageBox,'warning',lambda *args:warnings.append(args[-1]))
        clean.open_result_action.trigger()
        ticks=[]
        QTimer.singleShot(20,lambda:ticks.append(clean.map.snapshot))
        until(lambda:ticks)
        assert ticks==[before] and clean.map.snapshot is before and clean.file_progress.isVisible()
        release.set()
        until(lambda:clean.file_job is None)
        assert not warnings and clean.map.snapshot.time_s==pytest.approx(1.02)
        assert clean.bookmark_button.text()=='共同保存 1.02 秒'
        assert not clean.map_details.isVisible() and len(clean.timeline.events)==1
        table=clean.exit_table
        monitor=table.parentWidget()
        assert monitor.height()>=monitor.minimumSizeHint().height()
        assert clean.event_label.geometry().top()>table.geometry().bottom()
        for key in ('out','remaining','t95','t100'):
            label=clean.kpis[key]
            assert label.isVisible() and label.height()>=label.fontMetrics().height()
            assert label.width()>=label.fontMetrics().horizontalAdvance(label.text())
        assert table.viewport().rect().contains(table.visualItemRect(table.item(2,3)))
        assert not clean.compact_summary.isVisible() and 'B-v2 快 2.10 秒' in clean.curve_summary.text()
        from PySide6.QtGui import QImage,QPainter
        image=QImage(32,32,QImage.Format.Format_RGB32)
        with QPainter(image) as painter:
            for side in ('left','bottom'):
                specs=clean.plot.getAxis(side).generateDrawSpecs(painter)
                assert '0' in [text for _,_,text in specs[-1]]
        assert table.item(0,2).text()=='20' and table.item(2,1).text()=='已关闭'
        clean.pair_select.activated.emit(1)
        assert clean.map.snapshot.time_s==pytest.approx(1.02)
        assert table.item(0,2).text()=='15' and table.item(1,2).text()=='5' and table.item(2,1).text()=='已关闭'
        click_replay_event(clean,0,after=False)
        click_replay_event(clean,0)
        assert clean.map.snapshot.time_s==pytest.approx(1.02) and '左门' not in clean.map.opened
        clean.resize(894,464)
        until(lambda:clean.compact_summary.isVisible())
        assert 'B-v2 快 2.10 秒' in clean.compact_summary.text()
        assert len(clean.timeline.events)==1
        view=clean.view
        until(lambda:not clean.map_area.fit_timer.isActive() and len(list(view.exit_annotations()))==3)
        annotations=list(view.exit_annotations())
        assert {exit_id for exit_id,_,_ in annotations}=={'上门','左门','右门'}
        transform=view.viewportTransform()
        positions=[transform.map(QPointF(agent.x_m*40,agent.y_m*40)) for agent in clean.map.snapshot.active_positions]
        assert not any(rect.contains(position) for _,_,rect in annotations for position in positions)
        assert not view.ruler.geometry().intersects(view.viewport().geometry())
        clean.section_select.setCurrentText('结果')
        until(lambda:clean.curve_summary.isVisible() and not clean.view.isVisible())
        clean.section_select.setCurrentText('地图')
        until(lambda:clean.view.isVisible() and clean.compact_summary.isVisible())
        assert clean.map.snapshot.time_s==pytest.approx(1.02) and clean.map.snapshot.run_id==clean.results[1].run_id

        before=clean.map.snapshot
        next(package.parent.glob('*/replay.npz')).unlink()
        clean.open_result_action.trigger()
        until(lambda:clean.file_job is None)
        assert warnings and '对照包' in warnings[-1]
        assert clean.map.snapshot is before and '共同保存 1.02 秒'==clean.bookmark_button.text()
        monkeypatch.setattr(QFileDialog,'getOpenFileName',lambda *_:(str(later),'JSON (*.json)'))
        clean.open_result_action.trigger()
        until(lambda:clean.file_job is None)
        assert clean.map.snapshot.time_s==pytest.approx(2.0)
        clean.pair_select.activated.emit(0)
        clean.jump_to_end()
        assert clean.map.snapshot.time_s==pytest.approx(15.46)
        clean.pair_select.activated.emit(1)
        assert clean.map.snapshot.time_s==pytest.approx(13.36)
        assert '当前显示 B-v2 终态' in clean.status.text() and '共同回看最晚为 13.36 秒' in clean.status.text()
        assert clean.export_comparison_action.text()=='跳到共同终点并导出'
        monkeypatch.setattr(QFileDialog,'getExistingDirectory',lambda *_:'')
        clean.export_comparison_action.trigger()
        clean.pair_select.activated.emit(0)
        assert clean.map.snapshot.time_s==pytest.approx(15.46)
        clean.pair_select.activated.emit(1)
        monkeypatch.setattr(QFileDialog,'getExistingDirectory',lambda *_:str(tmp_path/'end'))
        clean.export_comparison_action.trigger()
        until(lambda:clean.file_job is None)
        clean.pair_select.activated.emit(0)
        assert clean.map.snapshot.time_s==pytest.approx(13.36)
        end_package,=(tmp_path/'end').glob('*/comparison.json')
        clean.load_history(end_package)
        assert clean.map.snapshot.time_s==pytest.approx(13.36)
    finally:
        release.set()
        until(lambda:clean.file_job is None)
        clean.close()
        until(lambda:not clean.retiring)


def test_responsive_720p_and_widescreen_columns_preserve_full_tables(window):
    window.resize(1280,720)
    until(lambda:window.view.isVisible() and window.plot.isVisible() and not window.content_views.compact)
    assert window.plot.height()>=240
    assert not window.map_details.isVisible()
    assert window.compare_button.text()=='A / B-v2 对照' and window.compare_button.icon().isNull()
    assert window.demo_panel_button.isVisible() and window.demo_panel_button.text()=='关门 A / B-v2 演示'
    assert window.editor_button.isVisible() and window.editor_button.text()=='格网编辑器'
    assert window.reset_action.isVisible() and window.reset_action.text()=='重置'
    assert window.primary.x()<window.reset_action.x()<window.step_button.x()
    assert not window.pause_button.isVisible() and not window.cancel_button.isVisible()
    assert window.export_menu.title()=='导出'
    assert not window.pair_button.isVisible() and not window.editor_action.isVisible()

    window.command('play')
    until(lambda:window.play_requested and window.primary.text()=='暂停' and window.reset_action.text()=='重置' and window.reset_action.isEnabled())
    window.primary.click()
    until(lambda:not window.play_requested and window.primary.text()=='继续')
    window.reset_action.click()
    until(lambda:not window.engaged and not window.play_requested and window.primary.text()=='开始仿真' and not window.reset_action.isEnabled())

    window.resize(1650,800)
    until(lambda:window.content_views.columns and window.view.isVisible())
    window.content_views.show_tab(RESULTS_TAB)
    until(lambda:window.stats.isVisible())
    assert not window.stats.horizontalScrollBar().isVisible()
    assert window.stats.horizontalHeader().length()==window.stats.viewport().width()


def test_single_person_zero_evacuation_keeps_zero_and_one_y_ticks(window):
    from PySide6.QtGui import QImage,QPainter

    window.mode.setCurrentIndex(0)
    window.scenes.setCurrentIndex(4)
    window.speed.setCurrentText('10×')
    window.reset()
    until(lambda:window.map.data is not None and window.map.data.scenario_id=='continuous-single')
    window.command('play')
    until(lambda:window.last_frame and window.last_frame.snapshot and window.last_frame.snapshot.time_s>=0.5)
    window.command('pause')
    until(lambda:window.last_frame and not window.last_frame.playing)
    assert window.last_frame.snapshot.evacuated_count==0
    probe=QImage(64,64,QImage.Format.Format_RGB32)
    with QPainter(probe) as painter:
        specs=window.plot.getAxis('left').generateDrawSpecs(painter)
    assert specs[-1] and [label for _,_,label in specs[-1]]==['0','1']


def test_mixed_preset_localizes_labels_and_zoom_buttons_scale_map(window):
    window.mode.setCurrentIndex(0)
    window.scenes.setCurrentIndex(7)
    window.reset()
    until(lambda:window.map.data is not None and window.map.data.scenario_id=='mixed-open-41')
    assert window.map_caption.text().startswith('混合人群 · 开放双门')
    assert {window.exit_table.item(row,0).text() for row in range(2)}=={'左门','右门'}
    until(lambda:not window.map_area.fit_timer.isActive() and window.view.transform().m11()>0)
    before=window.view.transform().m11()
    window.zoom_in_button.click()
    assert window.view.transform().m11()>before
    window.zoom_out_button.click()
    assert window.view.transform().m11()<before*1.25


def test_diagnostics_headers_and_stage_values_are_localized(window):
    window.diagnose.setChecked(True)
    window.speed.setCurrentText('10×')
    window.command('play')
    until(lambda:window.active_record and window.active_record.diagnostics,seconds=40)
    window.content_views.show_tab(DIAGNOSTICS_TAB)
    window.diag_type.setCurrentIndex(0)
    until(lambda:window.diag_table.isVisible() and window.diag_table.rowCount()>0)
    headers=[window.diag_table.horizontalHeaderItem(i).text() for i in range(window.diag_table.columnCount())]
    assert headers[:4]==['仿真步','时间（秒）','采样阶段','出口']
    assert window.diag_table.item(0,2).text()=='步末采样'
    assert window.diag_table.horizontalHeader().stretchLastSection()


def test_live_clock_live_t95_and_multi_row_history_table(window):
    assert window.diagnose.isChecked()
    assert window.live_clock.isVisible() and window.live_clock.text()=='0.00 秒'

    window.mode.setCurrentIndex(0)
    window.scenes.setCurrentIndex(0)
    window.speed.setCurrentText('10×')
    window.reset()
    until(lambda:window.last_frame and window.last_frame.duration_s is not None)
    window.tabs.setCurrentIndex(DIAGNOSTICS_TAB)
    assert window.diag_empty.isVisible() and window.diag_actions.isVisible()

    # Jump to 95.5% evacuated frame before end of classroom playback and confirm live T95 updates immediately.
    window.seek(72.0)
    until(lambda:window.map.snapshot and window.map.snapshot.evacuated_count>=190)
    assert window.live_clock.text()==f'{window.map.snapshot.time_s:.2f} 秒'
    assert window.kpis['t95'].text()!='—'

    window.jump_to_end()
    until(lambda:len(window.records)==1)
    window.policy.setCurrentIndex(2)
    window.start_new()
    until(lambda:len(window.records)==2,seconds=45)
    window.tabs.setCurrentIndex(RESULTS_TAB)
    assert not window.recent.isVisible()
    assert not window.result_controls.isVisible()
    assert not window.pair_info.isVisible()
    assert window.stats.isVisible() and window.stats.rowCount()==2
    assert not window.stats.horizontalScrollBar().isVisible()
    first_id=window.stats.item(1,0).data(Qt.ItemDataRole.UserRole)
    window.review_result_row(1,0)
    assert window.visible_record().result.run_id==first_id


def test_open_grid_scene_replaces_engaged_run_and_cold_status_explains_speed(window):
    from dataclasses import replace
    from safeflow.application.editing import paint_cell
    from safeflow.application.scenarios import bottleneck
    from safeflow.core.generation import generate_population

    # While an active simulation is engaged or paused on screen, sending a new grid scene switches immediately.
    until(lambda:window.last_frame and window.last_frame.snapshot)
    window.command('step')
    until(lambda:window.engaged)

    edited=bottleneck(1)
    edited=paint_cell(edited,30,8,'wall')
    edited=paint_cell(edited,10,23,'exit')
    edited=generate_population(edited,40,3)
    window.open_grid_scene(edited)
    until(lambda:window.map.data and len(window.map.data.agents)==40 and len(window.map.data.exits)==2)
    assert not window.settings_pending

    # Cold playback status clearly notes physical speed vs selected replay multiplier.
    window.mode.setCurrentIndex(0)
    window.speed.setCurrentText('10×')
    window.custom=replace(window.active_settings[0],scenario_id='cold-speed-note-check')
    window.reset()
    window.command('play')
    until(lambda:window.last_frame and window.last_frame.preparing and window.last_frame.calculated_time_s>0)
    assert '10× 回放' in window.status.text() and '全力推进' in window.status.text()
    window.cancel()
    until(lambda:not window.retiring)


def test_controls_visibility_demo_action_seek_retired_stats_retry_and_editor_close(window,tmp_path,monkeypatch):
    from PySide6.QtWidgets import QToolButton
    from safeflow.ui.continuous_services import RunRecord

    # Bug 3: medium width keeps demo action accessible in the '更多' menu.
    window.resize(1024,720)
    until(lambda:not window.content_views.compact and not window.demo_panel_button.isVisible())
    assert not window.demo_launch.isVisible() and window.demo_menu_action.isVisible()

    # Bug 1: group_select becomes visible once pairs exist, and pair_select stays visible in compact mode.
    root=asset_root()/'scenarios/continuous/interface-check'
    rec_a=RunRecord(read_result(root/'result-A.json'),'导入结果',root/'result-A.json')
    rec_b=RunRecord(read_result(root/'result-B2.json'),'导入结果',root/'result-B2.json')
    window.records[rec_a.result.run_id]=rec_a
    window.records[rec_b.result.run_id]=rec_b
    window.active_pair,_=window.register_pair(rec_a,rec_b)
    window.active_record=rec_b
    window.content_views.show_tab(RESULTS_TAB)
    window.update_controls()
    until(lambda:window.result_controls.isVisible() and window.group_select.isVisible())

    # Bug 9: retry_save retries active record save_error before stale failed_save.
    stale_calls=[]
    rec_b.path=tmp_path/'recovered-b.json'
    rec_b.save_error='disk error'
    window.failed_save=lambda:stale_calls.append('stale')
    window.retry_save()
    assert not stale_calls and not rec_b.save_error and rec_b.path.is_file()

    # Compact layout makes pair_select visible inside result_controls.
    window.resize(900,720)
    until(lambda:window.content_views.compact and window.result_controls.isVisible() and window.pair_select.isVisible())

    # Bug 2: seek before play engages playback and slices precomputed curve up to seek time.
    window.resize(1280,820)
    window.mode.setCurrentIndex(0)
    window.scenes.setCurrentIndex(0)
    window.reset()
    until(lambda:window.last_frame and window.last_frame.duration_s is not None)
    window.seek(72.0)
    until(lambda:window.engaged and window.times and window.times[-1]>=71.9)
    assert window.reset_action.isEnabled() and len(window.times)>10

    # Bug 4: retiring a live run via reset publishes the recovered cancelled run in stats.
    window.mode.setCurrentIndex(1)
    window.scenes.setCurrentIndex(3)
    window.reset()
    until(lambda:window.last_frame and window.last_frame.snapshot is not None)
    window.command('play')
    until(lambda:window.last_frame and window.last_frame.snapshot and window.last_frame.snapshot.step_index>=5)
    before=len(window.records)
    window.reset_current()
    until(lambda:len(window.records)>before and not window.retiring)
    assert window.stats.rowCount()==len(window.records)

    # Bug 10: closing ContinuousWindow closes opened MainWindow editors cleanly.
    window.open_editor()
    editor=window.editors[0]
    editor_destroyed=[]
    editor.destroyed.connect(lambda _=None:editor_destroyed.append(True))
    assert editor.isVisible()
    window.close()
    until(lambda:not window.isVisible() and not window.editors)
    assert editor_destroyed and not window.editors


def test_grid_15m_exit_supports_bv2_and_invalid_config_alerts_on_click(window,monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from safeflow.application.editing import paint_cell
    from safeflow.application.scenarios import auditorium
    from safeflow.continuous.models import Exit as CExit, ContinuousScenario, AgentInit as CPerson
    from safeflow.core.generation import generate_population

    # 3-cell (1.5m) custom grid exit switches cleanly to B-v2 & Live mode without stalling on '按新设置运行'.
    grid_scene=auditorium()
    grid_scene=paint_cell(grid_scene,grid_scene.width-1,10,'exit')
    grid_scene=paint_cell(grid_scene,grid_scene.width-1,11,'exit')
    grid_scene=paint_cell(grid_scene,grid_scene.width-1,12,'exit')
    grid_scene=generate_population(grid_scene,20,0)
    window.open_grid_scene(grid_scene)
    until(lambda:window.map.data and len(window.map.data.exits)==3)
    window.mode.setCurrentIndex(1)
    window.policy.setCurrentIndex(0)  # B-v2
    assert not window.settings_pending and window.active_policy=='B-v2' and window.mode.currentIndex()==1

    # Uncalibrated exit width (e.g. 2.5m) shows warning badge and alerts on clicking '按新设置运行'.
    warnings=[]
    monkeypatch.setattr(QMessageBox,'warning',lambda *args:warnings.append((args[1],args[2])))
    custom_25=ContinuousScenario('w25','2.5m 出口',10.,8.,(),(CExit('e1','right',2.,4.5),),(CPerson('p1',3.,3.),))
    window.apply_scene(custom_25,policy='nearest',immediate=True)
    window.policy.setCurrentIndex(0)
    assert window.settings_pending and window.stage.text()=='待调整' and window.primary.text()=='按新设置运行'
    window.primary.click()
    assert warnings and '服务率标定' in warnings[-1][1]
