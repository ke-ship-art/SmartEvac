"""Process-isolated numerical simulation with immutable desktop frames."""
import multiprocessing
from pathlib import Path
import queue
import time
from dataclasses import replace
from demo_support import DemoWorker,Frame,load_inputs

def run_live(output,diagnose,commands,connection):
    from safeflow.continuous import initialize_continuous
    from safeflow.continuous.diagnostics import Diagnostics
    from safeflow.storage.files import atomic_text
    from safeflow.storage.codec import dumps
    from safeflow.ui.continuous_services import write_diagnostics_manifest
    engine=None;generation=-1;playing=False;speed=1.;last=0.;due=time.monotonic();diagnostics=None
    started=False;terminal=None

    def publish(error=''):
        if terminal is not None and not error:
            connection.send((terminal, engine.config, terminal.diagnostic_path))
            return
        frame=Frame(generation,error=error) if engine is None else Frame(
            generation,engine.scenario,engine.snapshot(),tuple(sorted(engine.open_ids)),playing,
            error=error,movement_version=engine.config.movement_rule_version,dt_s=engine.config.dt_s,
            event_log=tuple(engine.event_log.values()))
        connection.send((frame,engine.config if engine else None,None))

    def finish():
        nonlocal terminal, playing
        playing=False
        result=engine.result()
        terminal=Frame(generation,engine.scenario,result.final_snapshot,tuple(sorted(engine.open_ids)),
                       result=result,movement_version=engine.config.movement_rule_version,
                       dt_s=engine.config.dt_s,event_log=result.event_log,saving=True)
        publish()
        save_error=''
        try:
            atomic_text(output,dumps(result))
        except OSError as exc:
            save_error=str(exc)
        diag_path=None
        diagnostics_error=''
        if diagnostics:
            path=Path(output).parent/('diagnostics_'+result.run_id)
            try:
                diagnostics.write(path,result)
                write_diagnostics_manifest(path,result)
                diag_path=path
            except OSError as exc:
                diagnostics_error=str(exc)
        terminal=replace(terminal,saving=False,save_error=save_error,diagnostic_path=diag_path,
                         diagnostics_error=diagnostics_error)
        publish()
    try:
        while True:
            try:incoming,action,payload=commands.get(timeout=max(0,due-time.monotonic()) if playing else None)
            except queue.Empty:action=None
            if action=='close':
                if engine and started and not engine.finished:
                    engine.cancel()
                    finish()
                return
            try:
                if action=='reset':
                    generation=incoming;playing=False;started=False;terminal=None;engine=None
                    diagnostics=Diagnostics() if diagnose else None
                    engine=initialize_continuous(*load_inputs(*payload),diagnostics=diagnostics)
                elif action is not None and incoming!=generation:continue
                elif action=='speed':speed=float(payload)
                elif action in ('play','pause','step'):
                    started=started or action in ('play','step')
                    playing=action=='play' and engine is not None and not engine.finished
                    if action=='step' and engine and not engine.finished:engine.step()
                elif action is None and engine and not engine.finished:engine.step()
                if engine and engine.finished and terminal is None:
                    finish()
                elif action is not None or not playing or time.monotonic()-last>=1/30:
                    publish();last=time.monotonic()
                due=time.monotonic()+(engine.config.dt_s/speed if engine else .02)
            except Exception as exc:playing=False;publish(str(exc) or type(exc).__name__)
    finally:connection.close()

class LiveWorker(DemoWorker):
    def __init__(self,output,diagnose=False):
        super().__init__(output,'continuous-process-bridge')
        self.diagnose=diagnose;self.config=None;self.diagnostic_path=None;self.process=None
    def run(self):
        context=multiprocessing.get_context('spawn');commands=context.Queue()
        connection,child=context.Pipe(duplex=False)
        self.process=context.Process(target=run_live,args=(self.output,self.diagnose,commands,child),daemon=True)
        closing=False;deadline=None
        try:
            self.process.start();child.close()
            while True:
                while True:
                    try:item=self.commands.get_nowait()
                    except queue.Empty:break
                    if item[1]=='reset':self.generation=item[0]
                    commands.put(item)
                    if item[1]=='close':closing=True;deadline=time.monotonic()+15
                try:available=connection.poll(.005)
                except (EOFError,OSError):
                    if not closing:self.send_frame(Frame(self.generation,error='计算通道提前关闭，请重新开始'))
                    break
                if available:
                    try:frame,self.config,self.diagnostic_path=connection.recv()
                    except (EOFError,OSError):
                        if not closing:self.send_frame(Frame(self.generation,error='计算进程意外结束，请重新开始'))
                        break
                    self.send_frame(frame)
                    continue
                if not self.process.is_alive():
                    if not closing and self.process.exitcode:self.send_frame(Frame(self.generation,error=f'计算进程退出：{self.process.exitcode}'))
                    break
                if closing and time.monotonic()>deadline:break
        finally:
            if self.process.pid:
                self.process.join(timeout=1)
                if self.process.is_alive():self.process.terminate();self.process.join(timeout=2)
            connection.close();child.close();commands.cancel_join_thread();commands.close()
