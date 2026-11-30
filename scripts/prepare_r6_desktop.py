"""Generate verified desktop trajectories for the current local source/runtime."""
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'scripts')]
from demo_support import load_inputs
from demo_trajectory import generate_trajectory,load_trajectory,trajectory_key

SCENES=['classroom-200.json','auditorium-300.json','bottleneck-100.json',
        'interface-check/scenario.json','single-person.json',
        'desktop-r5/reaction-delay-8.json','desktop-r5/three-exit-closure.json',
        'mixed-population-12.json','mixed-stationary-13.json','exit-cycles-12.json']

def main():
    base=ROOT/'scenarios/continuous'
    jobs=[(name,'nearest') for name in SCENES]
    jobs += [(name,'B-v2') for name in SCENES if name not in ('single-person.json','auditorium-300.json','bottleneck-100.json')]
    for name,policy in jobs:
        scene,config=load_inputs(base/name,base/'demo-config.json',policy)
        folder=base/'playback'/trajectory_key(scene,config)
        trace=load_trajectory(folder,scene,config) or generate_trajectory(scene,config,folder)
        print(f'{name} {policy}: {trace.result.status}, remaining={trace.result.metrics.remaining_count}, T100={trace.result.metrics.t100_s}',flush=True)
if __name__=='__main__':main()
