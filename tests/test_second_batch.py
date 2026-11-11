"""Performance changes must preserve the frozen 0.6.0 movement and routing."""

from dataclasses import replace
import hashlib
import json
from pathlib import Path
import types
from unittest.mock import patch
import zipfile

import numpy as np
import pytest
pytest.importorskip('jupedsim')

from safeflow.continuous import AgentInit, CloseEvent, ContinuousScenario, Exit, Rectangle
from safeflow.continuous import initialize_continuous, run_continuous_headless
from safeflow.continuous.geometry import Geometry
from safeflow.continuous.contact import constrain_motion
from test_exit_policies import config_for
from safeflow.continuous.engine import logical_digest

ROOT=Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def frozen():
    folder=ROOT/'experiments/second-batch'
    manifest=json.loads((folder/'baseline-manifest.json').read_text(encoding='utf-8'))
    archive=folder/'baseline-source.zip'
    assert hashlib.sha256(archive.read_bytes()).hexdigest()==manifest['archive_sha256']
    modules={}
    with zipfile.ZipFile(archive) as source:
        for name in ('navigation','geometry','backend'):
            filename=f'src/safeflow/continuous/{name}.py'
            code=source.read(filename)
            assert hashlib.sha256(code).hexdigest()==manifest['files'][filename]
            module=types.ModuleType(f'safeflow.continuous._frozen_{name}')
            module.__package__='safeflow.continuous'
            exec(compile(code, filename, 'exec'),module.__dict__)
            modules[name]=module
    modules['geometry'].VisibilityRouter=modules['navigation'].VisibilityRouter
    return modules


def scene():
    return ContinuousScenario('performance-small','performance-small',20.,12.,
        (Rectangle(9.,2.,11.,9.),),
        (Exit('l','left',5.,7.),Exit('r','right',5.,7.),Exit('t','top',9.,11.)),
        (AgentInit('a',5.,6.),AgentInit('b',15.,6.,reaction_time_s=2.)))


@pytest.mark.parametrize('radius',(.100001,.200001,.350001))
def test_cached_visibility_paths_match_frozen_geometry_including_corners(frozen,radius):
    old=frozen['geometry'].Geometry(scene(),{'l','r','t'})
    new=Geometry(scene(),{'l','r','t'})
    points=[(1.,1.),(5.,6.),(15.,6.),(8.7,1.3),(11.4,9.4),(10.,10.),
            (radius+.00001,5.5),(-radius/2,6.)]
    for exit_id in ('l','r','t'):
        for point in points:
            expected,cost=old.route(point,radius,exit_id)
            for _ in range(2):
                actual,actual_cost=new.route(point,radius,exit_id)
                assert actual_cost==cost
                if expected is None:assert actual is None
                else:np.testing.assert_array_equal(actual,expected)


def test_route_cache_has_exact_keys_bounded_memory_and_copies_waypoints():
    geometry=Geometry(scene(),{'l','r','t'})
    geometry.route_cache_limit=7
    with patch.object(geometry,'_route',wraps=geometry._route) as compute:
        waypoint,distance=geometry.route((5.,6.),.200001,'l')
        original=waypoint.copy()
        waypoint[:]=12345
        cached,cost=geometry.route((5.,6.),.200001,'l')
        np.testing.assert_array_equal(cached,original)
        assert cost==distance and compute.call_count==1
        nearby,nearby_cost=geometry.route((5.+1e-10,6.),.200001,'l')
        assert np.isfinite(nearby_cost) and np.linalg.norm(nearby-original)<1e-8
        assert compute.call_count==2
    for x in np.linspace(2.,7.,20):geometry.route((x,6.),.200001,'l')
    assert len(geometry.route_cache)==7


def test_exit_closure_does_not_reuse_open_exit_paths(frozen):
    open_geometry=Geometry(scene(),{'l','r','t'})
    assert open_geometry.route((5.,6.),.200001,'l')[0] is not None
    closed_geometry=Geometry(scene(),{'r','t'})
    expected,cost=frozen['geometry'].Geometry(scene(),{'r','t'}).route((5.,6.),.200001,'l')
    actual,actual_cost=closed_geometry.route((5.,6.),.200001,'l')
    assert expected is actual is None and actual_cost==cost


@pytest.mark.parametrize('policy',('nearest','B-v2'))
def test_complete_runs_match_frozen_navigation_and_rebuild_with_a_closure(frozen,policy):
    scenario=replace(scene(),events=(CloseEvent('close-top','t',3.),))
    config=config_for(scenario,policy) if policy!='nearest' else None
    actual=run_continuous_headless(scenario,config)
    with patch('safeflow.continuous.engine.Geometry',frozen['geometry'].Geometry), \
         patch('safeflow.continuous.engine.Backend',frozen['backend'].Backend):
        expected=run_continuous_headless(scenario,config)
    assert actual.status=='completed'
    assert actual.logical_digest==logical_digest(replace(expected,dependency_versions=actual.dependency_versions))


def test_rebuild_preserves_disconnected_component_membership_and_reaction_state(frozen):
    scenario=replace(scene(),walls=(Rectangle(9.8,0.,10.2,12.),),exits=scene().exits[:2],
        agents=(AgentInit('a',5.,6.,reaction_time_s=.1),AgentInit('b',15.,6.,desired_speed_m_s=.5)))
    actual=initialize_continuous(scenario)
    with patch('safeflow.continuous.engine.Geometry',frozen['geometry'].Geometry), \
         patch('safeflow.continuous.engine.Backend',frozen['backend'].Backend):
        expected=initialize_continuous(scenario)
    def force_rebuild(*args):
        accepted,corrections=constrain_motion(*args)
        return accepted,corrections+1
    for engine,backend_module in ((actual,'safeflow.continuous.backend'),(expected,None)):
        target=backend_module+'.constrain_motion' if backend_module else None
        context=(patch(target,side_effect=force_rebuild) if target else
                 patch.object(frozen['backend'],'constrain_motion',side_effect=force_rebuild))
        with context:
            for _ in range(12):
                engine.step()
                assert engine.status=='running'
                for agent_id,agent in engine.agents.items():
                    simulation,native_id=engine.backend.handles[agent_id]
                    np.testing.assert_array_equal(simulation.agent(native_id).position,agent.position)
        engine.cancel()
    result=actual.result()
    assert result.logical_digest==logical_digest(replace(expected.result(),dependency_versions=result.dependency_versions))
    assert len(actual.backend.parameters)==2


def test_departed_agents_release_parameter_templates():
    scenario=replace(scene(),walls=(),exits=(Exit('r','right',4.,8.),),
                     agents=(AgentInit('a',19.7,6.),))
    engine=initialize_continuous(scenario)
    while not engine.finished:engine.step()
    assert engine.status=='completed'
    assert not engine.backend.handles and not engine.backend.parameters
