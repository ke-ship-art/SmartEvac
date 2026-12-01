"""Capture full-window screenshots from genuine cached/live simulation states."""
import json
from collections import Counter
import time
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from .continuous_window import ContinuousWindow, DIAGNOSTICS_TAB
from .continuous_services import paired, report_html, export_result
from ..storage.files import atomic_text


def main(folder):
    out=Path(folder).resolve();out.mkdir(parents=True,exist_ok=True)
    app=QApplication.instance() or QApplication([])
    window=ContinuousWindow(out/'work');window.resize(1440,960);window.show()
    window.policy.setCurrentIndex(0);window.mode.setCurrentIndex(0)
    window.speed.setCurrentText('5×');window.command('play')
    deadline=time.monotonic()+240
    phase='classroom';finished=False;images=[];overview={};closure={};evidence={}
    receiver=None;package=None;capture_after=0.

    def capture(name):
        assert window.grab().save(str(out/name)),name
        images.append(name)

    def finish(evidence):
        nonlocal finished
        finished=True
        atomic_text(out/'showcase.json',json.dumps(evidence,ensure_ascii=False,indent=2))
        if receiver is not None:
            receiver.close()
        window.close()

    def poll():
        nonlocal phase, receiver, package, capture_after
        if finished:
            if not window.retiring:app.quit()
            return
        try:
            if time.monotonic()>deadline:raise TimeoutError(f'{phase}: {window.status.text()}')
            frame=window.last_frame
            if frame and frame.error:raise RuntimeError(frame.error)
            s=frame.snapshot if frame else None
            if phase=='classroom' and s and s.time_s>=12:
                phase='classroom-paused';window.command('pause')
            elif phase=='classroom-paused' and s and not frame.playing:
                assert len(frame.scenario.agents)==200 and len(s.active_positions)>0
                assert window.view.isVisible() and window.plot.isVisible()
                capture('01-全景界面.png');overview.update(time_s=s.time_s,remaining=len(s.active_positions),evacuated=s.evacuated_count)
                phase='closure';window.scenes.setCurrentIndex(6);window.start_new()
            elif phase=='closure' and s and s.time_s>=2 and '左门' not in frame.open_exits:
                phase='closure-paused';window.command('pause')
            elif phase=='closure-paused' and s and not frame.playing:
                assert len(frame.scenario.exits)==3 and '左门' not in frame.open_exits
                capture('02-出口关闭.png');closure.update(time_s=s.time_s,opened=list(frame.open_exits))
                phase='pair';window.scenes.setCurrentIndex(3);window.mode.setCurrentIndex(1)
                window.diagnose.setChecked(True);window.speed.setCurrentText('10×');window.start_comparison()
            elif phase=='pair' and len(window.results)==2 and not window.pair_input:
                assert paired(window.results)
                assert all(r.status=='completed' and r.metrics.remaining_count==0 for r in window.results)
                capture('03-策略对照.png')
                assert window.diag_dir and window.diag_table.rowCount()>0
                window.tabs.setCurrentIndex(DIAGNOSTICS_TAB)
                phase='diagnostics'
            elif phase=='diagnostics':
                capture('04-诊断图表.png')
                for record in window.cohort():
                    export_result(out,record.result,record.diagnostics,source=record.source)
                atomic_text(out/'A-B对照报告.html',report_html(
                    window.results,{record.result.run_id:record.source for record in window.cohort()}))
                evidence.update(screenshots=images,classroom=overview,closure=closure,
                                policies=[r.config.exit_policy for r in window.results],
                                t100_s=[r.metrics.t100_s for r in window.results],
                                digests=[r.logical_digest for r in window.results],
                                source_hash=window.results[0].source_hash)
                phase='closure-comparison'
                window.start_closure_demo()
                window.speed.setCurrentText('10×')
            elif phase=='closure-comparison' and len(window.results)==2 and not window.pair_input:
                window.jump_event(0)
                assert abs(window.map.snapshot.time_s-1.02)<1e-8
                window.export_pair_replay(parent=out/'handoff')
                assert window.file_job is not None
                phase='exporting-handoff'
            elif phase=='exporting-handoff' and window.file_job is None:
                package,=out.glob('handoff/*/comparison.json')
                receiver=ContinuousWindow(out/'receiver');receiver.resize(1180,760);receiver.show()
                receiver.begin_history_import(package)
                phase='importing-handoff'
            elif phase=='importing-handoff' and receiver.file_job is None:
                frames={}
                for index, record in enumerate(receiver.cohort()):
                    receiver.review_result_row(index,0)
                    snap=receiver.map.snapshot
                    assert abs(snap.time_s-1.02)<1e-8 and '左门' not in receiver.map.opened
                    assert receiver.timeline.isEnabled() and record.trajectory_path.is_relative_to(package.parent)
                    frames[record.result.config.exit_policy]=dict(Counter(p.target_exit_id for p in snap.active_positions))
                assert frames=={'nearest':{'上门':20},'B-v2':{'上门':15,'右门':5}}
                t100=[result.metrics.t100_s for result in receiver.results]
                assert t100==[15.46,13.36]
                assert receiver.pair_select.isVisible()
                evidence['handoff']={'file':str(package.relative_to(out)),'time_s':1.02,'assigned':frames,'t100_s':t100}
                capture_after=time.monotonic()+.3
                phase='capture-handoff'
            elif phase=='capture-handoff' and time.monotonic()>=capture_after and not receiver.map_area.fit_timer.isActive():
                assert receiver.size().toTuple()==(1180,760)
                table=receiver.exit_table
                numbers={key:(label.height(),label.fontMetrics().height())
                         for key,label in receiver.kpis.items() if label.isVisible()}
                assert len(numbers)==4 and all(height>=needed for height,needed in numbers.values())
                overlap=max(0,table.geometry().bottom()+1-receiver.event_label.geometry().top())
                assert overlap==0 and table.viewport().rect().contains(table.visualItemRect(table.item(2,3)))
                assert table.parentWidget().height()>=table.parentWidget().minimumSizeHint().height()
                displayed_exits=[name for _,name in receiver.exit_overview.visible_exits()]
                assert set(displayed_exits)=={'左门','上门','右门'}
                assert receiver.curve_summary.isVisible() and not receiver.compact_summary.isVisible()
                assert 'B-v2 快 2.10 秒' in receiver.curve_summary.text()
                view=receiver.view
                room=view.viewportTransform().mapRect(receiver.map.room_rect())
                labels=list(view.exit_annotations())
                assert {exit_id for exit_id,_,_ in labels}=={'左门','上门','右门'}
                assert all(not rect.intersects(room) for _,_,rect in labels)
                assert not view.ruler.geometry().intersects(view.viewport().geometry())
                evidence['handoff']['layout']={'logical_size':[receiver.width(),receiver.height()],
                    'dpr':receiver.devicePixelRatioF(),'number_heights':numbers,'table_event_overlap_px':overlap,
                    'exit_rows':[[table.item(row,col).text() for col in range(3)] for row in range(table.rowCount())],
                    'timing_rows':displayed_exits,'timing_heading':receiver.exit_overview.heading()}
                screenshot='05-交接回放.png'
                assert receiver.grab().save(str(out/screenshot))
                images.append(screenshot)
                finish({'passed':True,**evidence})
        except Exception as exc:
            finish({'passed':False,'phase':phase,'error':str(exc)})

    timer=QTimer();timer.timeout.connect(poll);timer.start(60)
    app.exec()
    return 0 if json.loads((out/'showcase.json').read_text(encoding='utf-8'))['passed'] else 1
