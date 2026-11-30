"""Prepare locally measured 0.6.1 demo inputs, not a replacement for upstream H1."""
from dataclasses import replace
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'scripts')]
from safeflow.continuous import AgentInit, CloseEvent, ContinuousScenario, Exit
from safeflow.continuous.calibration import calibrate
from safeflow.continuous.codec import config_from_dict
from safeflow.continuous.engine import validate
from safeflow.storage.codec import dumps,loads
from safeflow.storage.files import atomic_text
from demo_support import load_inputs
from demo_trajectory import generate_trajectory, load_trajectory, trajectory_key

SCENARIOS=ROOT/'scenarios/continuous'
LOCAL=SCENARIOS/'desktop-r5'


def prepare_inputs():
    base=config_from_dict(loads((SCENARIOS/'demo-config.json').read_text(encoding='utf-8')))
    evidence=calibrate(1.0,config=base,speed_m_s=1.0,radius_m=.2)
    config=replace(base,strategy_params=replace(base.strategy_params,service_rates=(evidence.rate,)))
    atomic_text(LOCAL/'calibration-width-1.json',dumps(evidence))
    atomic_text(LOCAL/'config.json',dumps(config))
    print(f'0.6.1 calibration: {evidence.rate.rate_per_s:g} people/s',flush=True)
    common=dict(width_m=14.,height_m=9.,walls=(),exits=(Exit('左门','left',3.,4.),Exit('右门','right',5.,6.)))
    reaction=ContinuousScenario('desktop-r5-reaction','反应延迟 · 本地联调',**common,agents=tuple(
        AgentInit(f'P{i+1}',5.+.8*(i%4),3.4+.85*(i//4),reaction_time_s=float(i%4)*1.5) for i in range(8)))
    exits=common.pop('exits')+(Exit('上门','top',6.5,7.5),)
    closure=ContinuousScenario('desktop-r5-closure','三出口关闭 · 本地联调',**common,exits=exits,agents=tuple(
        AgentInit(f'P{i+1:02}',2.2+.72*(i%5),2.8+.72*(i//5)) for i in range(20)),events=(CloseEvent('close-left','左门',1.),))
    for name,scene in [('reaction-delay-8.json',reaction),('three-exit-closure.json',closure)]:
        path=LOCAL/name
        atomic_text(path,dumps(scene));validate(*load_inputs(path,LOCAL/'config.json','B-v2'))


def prepare_traces():
    for path,policy in [(SCENARIOS/'classroom-200.json','B-v2'),
                        (SCENARIOS/'interface-check/scenario.json','B-v2'),
                        (SCENARIOS/'interface-check/scenario.json','nearest'),
                        (LOCAL/'reaction-delay-8.json','B-v2'),(LOCAL/'three-exit-closure.json','B-v2')]:
        scene,config=load_inputs(path,LOCAL/'config.json',policy)
        folder=SCENARIOS/'playback'/trajectory_key(scene,config)
        trace=load_trajectory(folder,scene,config) or generate_trajectory(scene,config,folder)
        if trace.result.status!='completed':raise RuntimeError(f'{path.name}: {trace.result.status}')
        print(f'{path.name} {policy}: T100={trace.result.metrics.t100_s:.2f}s',flush=True)


if __name__=='__main__':
    if '--inputs' in sys.argv:prepare_inputs()
    else:prepare_traces()
