"""Capture full-window screenshots from genuine cached/live simulation states."""
import json
import time
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from .continuous_window import ContinuousWindow
from .continuous_services import paired, report_html, export_result
from ..storage.files import atomic_text


def main(folder):
    out=Path(folder).resolve();out.mkdir(parents=True,exist_ok=True)
    app=QApplication.instance() or QApplication([])
    window=ContinuousWindow(out/'work');window.resize(1440,960);window.show()
    window.policy.setCurrentIndex(0);window.mode.setCurrentIndex(0)
    window.speed.setCurrentText('5×');window.command('play')
    deadline=time.monotonic()+240
    phase='classroom';finished=False;images=[];overview={};closure={}

    def capture(name):
        assert window.grab().save(str(out/name)),name
        images.append(name)

    def finish(evidence):
        nonlocal finished
        finished=True
        atomic_text(out/'showcase.json',json.dumps(evidence,ensure_ascii=False,indent=2))
        window.close()

    def poll():
        nonlocal phase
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
                phase='closure';window.scenes.setCurrentIndex(6);window.command('play')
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
                window.tabs.setCurrentIndex(1)
                phase='diagnostics'
            elif phase=='diagnostics':
                capture('04-诊断图表.png')
                for r in window.results:
                    export_result(out,r,window.diag_dir if r is window.results[-1] else None)
                atomic_text(out/'A-B对照报告.html',report_html(window.results))
                finish({'passed':True,'screenshots':images,'classroom':overview,'closure':closure,
                        'policies':[r.config.exit_policy for r in window.results],
                        't100_s':[r.metrics.t100_s for r in window.results],
                        'digests':[r.logical_digest for r in window.results],
                        'source_hash':window.results[0].source_hash})
        except Exception as exc:
            finish({'passed':False,'phase':phase,'error':str(exc)})

    timer=QTimer();timer.timeout.connect(poll);timer.start(60)
    app.exec()
    return 0 if json.loads((out/'showcase.json').read_text(encoding='utf-8'))['passed'] else 1
