from pathlib import Path
import sys
import pytest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from prepare_r6_desktop import SCENES
from demo_support import load_inputs
from safeflow.continuous.engine import initialize_continuous

@pytest.mark.parametrize('name',SCENES)
@pytest.mark.parametrize('policy',['nearest','B-v1','B-v2'])
def test_every_preset_policy_initializes_and_steps(name,policy):
    scene,config=load_inputs(ROOT/'scenarios/continuous'/name,ROOT/'scenarios/continuous/demo-config.json',policy)
    engine=initialize_continuous(scene,config)
    engine.step()
    assert engine.snapshot().time_s>0
    assert engine.status!='error'
    assert engine.config.exit_policy==policy

def test_single_person_uses_measured_width_and_speed():
    from safeflow.storage.codec import loads
    from safeflow.continuous.policies import population_profile,profile_signature
    base=ROOT/'scenarios/continuous'
    scene,config=load_inputs(base/'single-person.json',base/'demo-config.json','B-v2')
    record=loads((base/'calibration-single-person.json').read_text(encoding='utf8'))
    rate=config.strategy_params.service_rates[0]
    assert rate.width_m==2.
    assert rate.calibration_id==record['rate']['calibration_id']
    assert rate.motion_signature==profile_signature(config,population_profile(scene.agents))
