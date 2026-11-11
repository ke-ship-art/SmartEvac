"""Native synchronization ownership, atomic failures and real kernel identity."""
from pathlib import Path
import json
from unittest.mock import patch

import numpy as np
import pytest
pytest.importorskip('jupedsim')

from safeflow.continuous import AgentInit, ContinuousScenario, Exit, initialize_continuous
from safeflow.continuous.native_backend import NativeSimulation, native_api, native_build
from safeflow.continuous.native_backend import verify_library, build_dependency, runtime_info


def engine():
    scene=ContinuousScenario('native','native',10.,6.,(),(Exit('r','right',2.,4.),),
        (AgentInit('a',2.,2.5),AgentInit('b',3.,3.5)))
    return initialize_continuous(scene)


@pytest.mark.parametrize('fault',('nan','inf','duplicate','unknown','count','length'))
def test_invalid_sync_is_atomic(fault):
    instance=engine();sim=instance.backend.simulations[0][1]
    ids=[value[1] for value in instance.backend.handles.values()]
    original=[sim.agent(key).position for key in ids]
    positions=list(original);positions[0]=(original[0][0]+.1,original[0][1])
    keys=list(ids)
    if fault in ('nan','inf'):positions[-1]=(float(fault),0.)
    elif fault=='duplicate':keys[-1]=keys[0]
    elif fault=='unknown':keys[-1]=2**62
    elif fault=='count':keys=keys[:-1];positions=positions[:-1]
    else:positions=positions[:-1]
    with pytest.raises((ValueError,RuntimeError)):sim.sync(keys,positions)
    assert [sim.agent(key).position for key in ids]==original
    instance.cancel()


def test_repeated_corrections_keep_native_ids_and_avoid_new_agents():
    instance=engine();sim=instance.backend.simulations[0][1]
    ids={key:value[1] for key,value in instance.backend.handles.items()}
    from safeflow.continuous.contact import constrain_motion
    def force_correction(*args):
        accepted,corrections=constrain_motion(*args)
        return accepted,corrections+1
    with patch('safeflow.continuous.backend.constrain_motion',side_effect=force_correction):
        for _ in range(20):instance.step()
    assert {key:value[1] for key,value in instance.backend.handles.items()}==ids
    assert sim.added_count==2 and sim.sync_count==20
    for key,agent in instance.agents.items():
        np.testing.assert_array_equal(sim.agent(ids[key]).position,agent.position)
    instance.cancel()


def test_cancel_closes_native_resources_but_keeps_python_result():
    instance=engine();sim=instance.backend.simulations[0][1]
    instance.step();before=instance.snapshot().active_positions
    instance.cancel();instance.cancel()
    assert sim._handle is None
    assert instance.result().final_snapshot.active_positions==before
    assert instance.result().metrics.remaining_count==2
    with pytest.raises(RuntimeError,match='关闭'):sim.iterate()


def test_failed_native_constructor_frees_all_intermediate_handles():
    instance=engine();geometry=instance.geometry.walkable;instance.cancel()
    api=native_api();checked=api.checked
    def fail(name,*arguments):
        if name=='JPS_GeometryBuilder_Build':raise RuntimeError('injected constructor failure')
        return checked(name,*arguments)
    with patch.object(api,'checked',side_effect=fail), \
         patch.object(api,'JPS_OperationalModel_Free',wraps=api.JPS_OperationalModel_Free) as free_model, \
         patch.object(api,'JPS_GeometryBuilder_Free',wraps=api.JPS_GeometryBuilder_Free) as free_geo, \
         patch.object(api,'JPS_CollisionFreeSpeedModelV2Builder_Free',wraps=api.JPS_CollisionFreeSpeedModelV2Builder_Free) as free_builder:
        with pytest.raises(RuntimeError,match='injected'):NativeSimulation(geometry,.02)
    assert (free_model.call_count,free_geo.call_count,free_builder.call_count)==(1,1,1)


@pytest.mark.parametrize('fault',('missing','corrupt','abi'))
def test_library_validation_rejects_missing_or_mismatched_assets(tmp_path,fault):
    directory=Path(tmp_path);build=native_build()
    manifest={'abi_version':1,'upstream_version':'1.4.2','revision':'test','sha256':build.sha256}
    if fault!='missing':(directory/'smartevac_jupedsim.dll').write_bytes(b'not the compiled library')
    if fault=='abi':manifest['abi_version']=2
    (directory/'library.json').write_text(json.dumps(manifest),encoding='utf-8')
    with pytest.raises(RuntimeError,match='校验失败'):verify_library(directory)


def test_result_records_exact_native_build_and_actual_loaded_path():
    instance=engine();instance.cancel();result=instance.result()
    name,version=build_dependency()
    assert dict(result.dependency_versions)[name]==version
    info=runtime_info()
    assert Path(info['path'])==native_build().path
    assert info['sha256']==native_build().sha256
