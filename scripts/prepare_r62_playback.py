"""Prepare all 30 actual preset trajectories in independent worker processes."""
from concurrent.futures import ProcessPoolExecutor,as_completed
from pathlib import Path
import json,sys,time
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'scripts')]
from prepare_r6_desktop import SCENES
from demo_support import load_inputs
from demo_trajectory import generate_trajectory,load_trajectory,trajectory_key

def prepare(job):
    name,policy=job;start=time.perf_counter();base=ROOT/'scenarios/continuous'
    scene,config=load_inputs(base/name,base/'demo-config.json',policy)
    folder=base/'playback'/trajectory_key(scene,config)
    trace=load_trajectory(folder,scene,config)
    reused=trace is not None
    if trace is None:trace=generate_trajectory(scene,config,folder)
    assert trace and trace.result.status!='error'
    return {'scene':name,'policy':policy,'key':folder.name,'reused':reused,'seconds':time.perf_counter()-start,'status':trace.result.status,'t100_s':trace.result.metrics.t100_s,'logical_digest':trace.result.logical_digest}

def main():
    records=[]
    with ProcessPoolExecutor(max_workers=3) as pool:
        for future in as_completed([pool.submit(prepare,(name,policy)) for name in SCENES for policy in ('nearest','B-v1','B-v2')]):
            record=future.result();records.append(record);print(json.dumps(record),flush=True)
    folder=ROOT/'experiments/output';folder.mkdir(parents=True,exist_ok=True)
    (folder/'r62-playback-inventory.json').write_text(json.dumps(records,indent=2),encoding='utf8')
if __name__=='__main__':main()
