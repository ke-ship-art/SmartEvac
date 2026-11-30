"""Reproduce the independent service-rate evidence for the single-person demo."""
from pathlib import Path
import sys
from dataclasses import replace
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'scripts')]
from safeflow.continuous.calibration import calibrate,rates_for
from safeflow.continuous.models import StrategyParams
from safeflow.storage.codec import dumps
from demo_support import load_inputs

def main():
    base=ROOT/'scenarios/continuous'
    scene,config=load_inputs(base/'single-person.json',base/'demo-config.json','nearest')
    evidence=calibrate(2.,config=config,speed_m_s=1.3,radius_m=.2)
    params=StrategyParams(service_rates=rates_for(scene,[evidence],config=config))
    config=replace(config,exit_policy='B-v2',strategy_params=params)
    (base/'single-person.config.json').write_text(dumps(config),encoding='utf8')
    (base/'calibration-single-person.json').write_text(dumps(evidence),encoding='utf8')
    print(f'Measured service rate: {evidence.rate.rate_per_s:g} people/s')

if __name__=='__main__':main()
