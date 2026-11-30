"""Source/frozen Qt integration check using the six-person continuous example."""
import json
import time
from pathlib import Path
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer
from .continuous_window import ContinuousWindow
from .continuous_services import asset_root,report_html,export_result
from ..storage.files import atomic_text

def main(folder):
    out=Path(folder).resolve();out.mkdir(parents=True,exist_ok=True)
    app=QApplication.instance() or QApplication([])
    w=ContinuousWindow(out/'work');w.scenes.setCurrentIndex(3);w.mode.setCurrentIndex(1)
    w.diagnose.setChecked(True);w.speed.setCurrentText('10×');w.show()
    seen=set();deadline=time.monotonic()+90;finished=False
    def poll():
        nonlocal finished
        if w.last_frame and w.last_frame.snapshot:
            s=w.last_frame.snapshot
            seen.add(tuple((p.agent_id,p.x_m,p.y_m) for p in s.active_positions))
            if len(seen)==3:w.grab().save(str(out/'moving.png'))
        if not finished and (w.results or time.monotonic()>deadline):
            finished=True
            try:
                assert w.results and w.results[0].status=='completed'
                r=w.results[0];assert len(seen)>3
                export_result(out,r,w.diag_dir)
                atomic_text(out/'report.html',report_html([r]));w.grab().save(str(out/'result.png'))
                atomic_text(out/'smoke.json',json.dumps({'passed':True,'digest':r.logical_digest,'source_hash':r.source_hash,'t100_s':r.metrics.t100_s,'position_frames':len(seen),'remaining':r.metrics.remaining_count},indent=2))
            except Exception as exc:atomic_text(out/'smoke.json',json.dumps({'passed':False,'error':str(exc)}))
            w.close()
        if finished and not w.retiring:app.quit()
    timer=QTimer();timer.timeout.connect(poll);timer.start(30)
    QTimer.singleShot(700,lambda:w.command('play'))
    app.exec()
    return 0 if json.loads((out/'smoke.json').read_text())['passed'] else 1
