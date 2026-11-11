"""Regenerate small desktop handoff samples and check diagnostic neutrality."""

from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))

from safeflow.application.experiment import atomic_write,implementation_hash
from safeflow.continuous import initialize_continuous,run_continuous_headless
from safeflow.continuous.codec import scenario_from_dict,config_from_dict
from safeflow.continuous.diagnostics import Diagnostics
from safeflow.storage.codec import loads,dumps


def main():
    folder=ROOT/'scenarios/continuous/interface-check'
    scenario=scenario_from_dict(loads((folder/'scenario.json').read_text(encoding='utf-8')))
    expected={}
    for label in ('A','B2'):
        config=config_from_dict(loads((folder/f'config-{label}.json').read_text(encoding='utf-8')))
        diagnostics=Diagnostics()
        engine=initialize_continuous(scenario,config,diagnostics=diagnostics)
        engine.step()
        atomic_write(folder/f'snapshot-{label}.json',dumps(engine.snapshot()))
        while not engine.finished:engine.step()
        result=engine.result()
        plain=run_continuous_headless(scenario,config)
        if result.logical_digest!=plain.logical_digest:
            raise RuntimeError('Diagnostics changed logical output')
        atomic_write(folder/f'result-{label}.json',dumps(result))
        diagnostics.write(folder/f'diagnostics-{label}',result)
        expected[label]={'logical_digest':result.logical_digest,'status':result.status,
                         't95_s':result.metrics.t95_s,'t100_s':result.metrics.t100_s,
                         'remaining':result.metrics.remaining_count}
    atomic_write(folder/'expected.json',dumps(expected))
    atomic_write(ROOT/'docs/engine-interface-verification.json',dumps({
        'source_hash':implementation_hash(),'program_version':result.program_version,
        'samples':expected,'diagnostics_neutral':True,'passed':True}))
    print(dumps(expected))


if __name__=='__main__':main()
