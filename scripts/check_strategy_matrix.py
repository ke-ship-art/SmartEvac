"""Run every preset/policy/mode combination through the actual desktop UI."""
import json,time
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from safeflow.ui.continuous_window import ContinuousWindow,POLICIES
from safeflow.storage.files import atomic_text

def main(folder):
 out=Path(folder).resolve();out.mkdir(parents=True,exist_ok=True)
 app=QApplication.instance() or QApplication([])
 w=ContinuousWindow(out/'work');w.show();w.speed.setCurrentText('10×')
 jobs=[(mode,scene,policy) for mode in (0,1) for scene in range(w.scenes.count()) for policy in (0,2,1)]
 rows=[];position=0;phase='moving';finished=False;deadline=0.
 def start():
  nonlocal deadline,phase
  mode,scene,policy=jobs[position]
  w.mode.setCurrentIndex(mode);w.scenes.setCurrentIndex(scene);w.policy.setCurrentIndex(policy)
  w.command('play');deadline=time.monotonic()+90;phase='moving'
 def finish(error=''):
  nonlocal finished
  finished=True
  atomic_text(out/'matrix.json',json.dumps({'passed':not error,'expected':len(jobs),'cases':rows,'error':error},ensure_ascii=False,indent=2))
  w.close()
 def poll():
  nonlocal phase,position
  if finished:
   if not w.retiring:app.quit()
   return
  try:
   if time.monotonic()>deadline:raise TimeoutError(w.status.text())
   f=w.last_frame
   if f and f.error:raise RuntimeError(f.error)
   if phase=='moving' and f and f.snapshot and f.snapshot.time_s>=.4:
    w.command('pause');phase='paused'
   elif phase=='paused' and f and not f.playing:
    mode,scene,policy=jobs[position]
    config=w.worker.config
    assert config.exit_policy==POLICIES[policy],(config.exit_policy,POLICIES[policy])
    row={'scene':w.scenes.currentText(),'scene_index':scene,'policy':config.exit_policy,'mode':mode,'time_s':f.snapshot.time_s,'preparing':f.preparing,'generation':w.generation}
    rows.append(row);print(json.dumps(row,ensure_ascii=True),flush=True)
    if scene in (4,7) and policy==0:
     assert w.grab().save(str(out/f'mode-{mode}-scene-{scene}.png'))
    position+=1
    if position==len(jobs):finish()
    else:start()
  except Exception as exc:finish(f'case {jobs[position]}: {exc}')
 start();timer=QTimer();timer.timeout.connect(poll);timer.start(60);app.exec()
 return 0 if json.loads((out/'matrix.json').read_text(encoding='utf8'))['passed'] else 1
