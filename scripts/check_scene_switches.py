"""Exercise the real desktop event loop and capture full windows after switches."""
import json,time
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from safeflow.ui.continuous_window import ContinuousWindow
from safeflow.storage.files import atomic_text

def main(folder):
 out=Path(folder).resolve();out.mkdir(parents=True,exist_ok=True)
 app=QApplication.instance() or QApplication([])
 w=ContinuousWindow(out/'work');w.show();w.speed.setCurrentText('10×')
 rows=[];index=0;phase='moving';deadline=time.monotonic()+120;finished=False
 w.command('play')
 def poll():
  nonlocal index,phase,deadline,finished
  if finished:
   if not w.retiring:app.quit()
   return
  try:
   if time.monotonic()>deadline:raise TimeoutError(w.status.text())
   frame=w.last_frame
   if frame and frame.error:raise RuntimeError(frame.error)
   if phase=='moving' and frame and frame.snapshot and frame.snapshot.time_s>=.4:
    w.command('pause');phase='paused'
   elif phase=='paused' and frame and not frame.playing:
    name=f'{index+1:02d}-场景界面.png';assert w.grab().save(str(out/name))
    rows.append({'index':index,'label':w.scenes.currentText(),'scenario_id':frame.scenario.scenario_id,'time_s':frame.snapshot.time_s,'positions':len(frame.snapshot.active_positions),'screenshot':name})
    index+=1
    if index==w.scenes.count():
     atomic_text(out/'switch-check.json',json.dumps({'passed':True,'scenes':rows},ensure_ascii=False,indent=2));finished=True;w.close()
    else:
     w.scenes.setCurrentIndex(index);w.command('play');phase='moving';deadline=time.monotonic()+120
  except Exception as exc:
   atomic_text(out/'switch-check.json',json.dumps({'passed':False,'scenes':rows,'error':str(exc)},ensure_ascii=False,indent=2));finished=True;w.close()
 timer=QTimer();timer.timeout.connect(poll);timer.start(60);app.exec()
 return 0 if json.loads((out/'switch-check.json').read_text(encoding='utf8'))['passed'] else 1
