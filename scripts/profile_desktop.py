"""Measure actual event-loop cadence and numerical frame cadence for all presets."""
import json,time
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from safeflow.ui.continuous_window import ContinuousWindow,POLICIES
from safeflow.storage.files import atomic_text

def main(folder):
    out=Path(folder).resolve();out.mkdir(parents=True,exist_ok=True)
    app=QApplication.instance() or QApplication([]);w=ContinuousWindow(out/'work');w.show()
    w.mode.setCurrentIndex(0);w.speed.setCurrentText('1×')
    jobs=[(scene,policy) for scene in range(w.scenes.count()) for policy in (0,2,1)]
    index=0;phase='ready';deadline=0.;start=0.;previous=0.;times=[];gaps=[];rows=[];finished=False
    def begin():
        nonlocal phase,deadline,times,gaps
        scene,policy=jobs[index];w.scenes.setCurrentIndex(scene);w.policy.setCurrentIndex(policy)
        if w.settings_pending:
            w.reset()
        phase='ready';deadline=time.perf_counter()+40;times=[];gaps=[]
    def finish(error=''):
        nonlocal finished
        finished=True;atomic_text(out/'performance.json',json.dumps({'passed':not error,'cases':rows,'error':error},ensure_ascii=False,indent=2));w.close()
    def poll():
        nonlocal index,phase,start,previous
        if finished:
            if not w.retiring:app.quit()
            return
        try:
            now=time.perf_counter();f=w.last_frame
            if now>deadline:raise TimeoutError(w.status.text())
            if f and f.error:raise RuntimeError(f.error)
            if phase=='ready' and f and f.snapshot:
                assert w.worker.trace is not None,'缺少完整回放缓存'
                phase='run';start=previous=now;w.command('play')
            elif phase=='run':
                if now-start>.25:gaps.append((now-previous)*1000)
                previous=now
                if f and f.snapshot and (not times or times[-1][1]!=f.snapshot.time_s):times.append((now,f.snapshot.time_s))
                if now-start>=1.75:
                    assert len(times)>15,(w.scenes.currentText(),len(times))
                    order=sorted(gaps);row={'scene':w.scenes.currentText(),'policy':POLICIES[jobs[index][1]],'cached':True,'frames':len(times),'observed_fps':(len(times)-1)/(times[-1][0]-times[0][0]),'timer_p95_ms':order[int(.95*(len(order)-1))],'timer_max_ms':max(gaps)}
                    rows.append(row);print(json.dumps(row,ensure_ascii=True),flush=True);w.command('pause')
                    if index in (0,3,4):w.grab().save(str(out/f'scene-{jobs[index][0]}-{POLICIES[jobs[index][1]]}.png'))
                    index+=1
                    if index==len(jobs):finish()
                    else:begin()
        except Exception as exc:finish(str(exc))
    begin();timer=QTimer();timer.timeout.connect(poll);timer.start(16);app.exec()
    return 0 if json.loads((out/'performance.json').read_text(encoding='utf8'))['passed'] else 1


def main_live(folder):
    out=Path(folder).resolve();out.mkdir(parents=True,exist_ok=True)
    app=QApplication.instance() or QApplication([])
    w=ContinuousWindow(out/'work');w.scenes.setCurrentIndex(1);w.policy.setCurrentIndex(2);w.mode.setCurrentIndex(1);w.show();w.command('play')
    gaps=[];previous=start=time.perf_counter();closing=False
    def poll():
        nonlocal previous,closing
        now=time.perf_counter();gaps.append((now-previous)*1000);previous=now
        if now-start>8 and not closing:
            closing=True;order=sorted(gaps)
            atomic_text(out/'live-performance.json',json.dumps({'scene':'auditorium-300','policy':'B-v1','timer_p95_ms':order[int(.95*(len(order)-1))],'timer_max_ms':max(gaps),'samples':len(gaps),'simulation_s':w.last_frame.snapshot.time_s if w.last_frame and w.last_frame.snapshot else None},indent=2));w.close()
        if closing and not w.retiring:app.quit()
    timer=QTimer();timer.timeout.connect(poll);timer.start(16);app.exec();return 0
