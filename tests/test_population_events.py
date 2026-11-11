"""Mixed-population admission, service-rate identity and reversible exit events."""
from dataclasses import replace
import math
from unittest.mock import patch

import numpy as np
import pytest

from safeflow.continuous import (AgentInit, ContinuousConfig, ContinuousScenario, Exit,
    ExitEvent, PopulationClass, ServiceRate, StrategyParams, initialize_continuous,
    run_continuous_headless)
from safeflow.continuous.calibration import calibrate
from safeflow.continuous.codec import result_from_dict, scenario_from_dict
from safeflow.continuous.engine import input_payload
from safeflow.continuous.policies import POLICIES, population_profile, profile_signature, normalize_profile
from safeflow.core.simulation import canonical_hash
from safeflow.storage.codec import dumps, loads
from safeflow.storage.models import to_dict


def scene():
    return ContinuousScenario("mixed", "mixed", 8., 6., (),
        (Exit("l", "left", 2., 3.), Exit("r", "right", 2., 3.)),
        (AgentInit("slow", 2., 2., .6, .24, .4),
         AgentInit("fast", 2., 3., 1.2, .18),
         AgentInit("still", 4., 4., 0., .3)))


def config_for(scenario, policy="B-v2"):
    config = ContinuousConfig(exit_policy=policy, max_steps=1600, stall_window_s=.3)
    signature = profile_signature(config, population_profile(scenario.agents))
    # Unit-test rates check scheduling behavior, not calibrated performance claims.
    rates = tuple(ServiceRate(e.exit_id, e.end_m-e.start_m, 1., "unit-test-only", signature)
                  for e in scenario.exits)
    return replace(config, strategy_params=StrategyParams(service_rates=rates))


def test_profile_ignores_ids_order_scale_reaction_and_immobile_bystanders():
    base = population_profile(scene().agents)
    assert base == (PopulationClass(.6, .24), PopulationClass(1.2, .18))
    assert normalize_profile([PopulationClass(1.2,.18,6), PopulationClass(.6,.24,2),
                              PopulationClass(.6,.24,4)]) == base
    agents = [replace(a, agent_id=f"copy{i}", reaction_time_s=9.)
              for i,a in enumerate(scene().agents*2)]
    assert population_profile(reversed(agents)) == base


@pytest.mark.parametrize("fault", (PopulationClass(0.,.2), PopulationClass(1.,0.),
    PopulationClass(math.nan,.2), PopulationClass(1.,.2,0), PopulationClass(1.,.2,True)))
def test_invalid_calibration_profile_rejected(fault):
    with pytest.raises(ValueError): normalize_profile((fault,))


def test_homogeneous_signature_remains_compatible():
    from safeflow.continuous.policies import motion_signature
    assert profile_signature(ContinuousConfig(), (PopulationClass(1.,.2,50),)) == motion_signature(ContinuousConfig(),1.,.2)


@pytest.mark.parametrize("policy", POLICIES)
def test_every_policy_accepts_mixed_bodies_and_preserves_stationary_person(policy):
    scenario = scene()
    engine = initialize_continuous(scenario, config_for(scenario,policy))
    assert engine.policy.walks()["still"] == {}
    origin = engine.agents["still"].position.copy()
    for _ in range(40):
        before = {key:a.position.copy() for key,a in engine.agents.items()}
        engine.step()
        assert not engine.finished
        for key,agent in engine.agents.items():
            assert np.linalg.norm(agent.position-before[key]) <= agent.init.desired_speed_m_s*.02+1e-9
        np.testing.assert_array_equal(engine.agents["still"].position, origin)
    while not engine.finished: engine.step()
    result = engine.result()
    assert result.status == "stalled"
    assert {r.agent_id for r in result.exit_events} == {"slow","fast"}
    assert result.metrics.remaining_count == 1 and result.metrics.t100_s is None
    assert result.metrics.t95_s is None and result.metrics.completion_rate == 2/3
    assert result_from_dict(loads(dumps(result))) == result


def test_mixture_cannot_reuse_homogeneous_or_wrong_composition_calibration():
    scenario = scene(); config = config_for(scenario)
    for profile in ((PopulationClass(1.,.2),), (PopulationClass(.6,.24,2),PopulationClass(1.2,.18))):
        bad = tuple(replace(rate,motion_signature=profile_signature(config,profile))
                    for rate in config.strategy_params.service_rates)
        with pytest.raises(ValueError,match="组成"):
            initialize_continuous(scenario,replace(config,strategy_params=StrategyParams(service_rates=bad)))


@pytest.mark.parametrize("policy", ("capacity", "capacity-safe", "B-v2"))
def test_zero_only_population_needs_no_departure_calibration(policy):
    scenario = replace(scene(), agents=(scene().agents[-1],))
    result = run_continuous_headless(scenario,ContinuousConfig(exit_policy=policy,stall_window_s=.1))
    assert result.status == "stalled" and result.metrics.evacuated_count == 0


def test_reaction_time_and_individual_speed_enter_mixed_arrival_prediction():
    scenario = scene(); engine = initialize_continuous(scenario,config_for(scenario))
    walks = engine.policy.walks()
    assert engine.policy.arrival_times(walks)["slow"]["l"] == walks["slow"]["l"]+.4
    engine.step_index = 30
    assert engine.policy.arrival_times(walks)["slow"] == walks["slow"]
    engine.cancel()


def event_scene(events, *, portal_occupied=False):
    person = AgentInit("a",7.85 if portal_occupied else 2.,2.5, reaction_time_s=2.)
    return replace(scene(), agents=(person,), exits=(scene().exits[1],), events=events)


def test_close_all_then_reopen_waits_and_completes():
    scenario = event_scene((ExitEvent("close","r",0.),ExitEvent("open","r",.3,"open")))
    result = run_continuous_headless(scenario)
    assert result.status == "completed"
    assert [e.status for e in result.event_log] == ["applied","applied"]
    assert result.event_log[1].actual_time_s == .3
    assert result.final_snapshot.open_exit_ids == ("r",)


def test_reopen_supersedes_delayed_close_even_at_its_failure_deadline():
    scenario = event_scene((ExitEvent("close","r",0.),ExitEvent("open","r",.1,"open")),portal_occupied=True)
    engine = initialize_continuous(scenario,ContinuousConfig(event_max_delay_s=.1))
    for _ in range(6): engine.step()
    assert engine.status == "running" and engine.open_ids == {"r"}
    assert engine.event_log["close"].status == "superseded"
    assert engine.event_log["close"].superseded_by == "open"
    assert engine.event_log["open"].status == "noop"
    engine.cancel()
    assert result_from_dict(loads(dumps(engine.result()))) == engine.result()


def test_multiple_close_open_cycles_and_noop_events():
    events = tuple(ExitEvent(key,"r",time,action) for key,time,action in (
        ("c1",0.,"close"),("c2",.02,"close"),("o1",.04,"open"),
        ("o2",.06,"open"),("c3",.08,"close"),("o3",.1,"open")))
    result = run_continuous_headless(event_scene(events))
    assert result.status == "completed"
    assert [r.status for r in result.event_log] == ["applied","noop","applied","noop","applied","applied"]


def test_same_time_last_id_wins_and_storage_order_is_irrelevant():
    events = (ExitEvent("a-close","r",0.),ExitEvent("z-open","r",0.,"open"))
    first = run_continuous_headless(event_scene(events))
    second = run_continuous_headless(event_scene(tuple(reversed(events))))
    assert first.logical_digest == second.logical_digest
    assert [r.status for r in first.event_log] == ["superseded","noop"]


def test_timeout_and_cancel_retain_future_reopen_and_people():
    scenario = event_scene((ExitEvent("close","r",0.),ExitEvent("open","r",100.,"open")))
    config = ContinuousConfig(max_steps=3)
    result = run_continuous_headless(scenario,config)
    assert result.status == "timeout" and result.metrics.remaining_count == 1
    assert result.event_log[-1].status == "pending" and result.event_log[-1].action == "open"
    engine = initialize_continuous(scenario); engine.step(); engine.cancel()
    assert engine.result().status == "cancelled" and engine.result().event_log[-1].status == "pending"


def test_reopening_triggers_nearest_reselection_and_capacity_reassessment():
    scenario = replace(scene(), agents=(AgentInit("a",1.,2.5,reaction_time_s=2.),), events=(
        ExitEvent("close","l",0.),ExitEvent("open","l",.1,"open")))
    for policy in ("nearest","capacity-safe","B-v2"):
        engine = initialize_continuous(scenario,config_for(scenario,policy))
        with patch.object(engine.policy,"initialize",wraps=engine.policy.initialize) as rebalance:
            for _ in range(6):engine.step()
            assert rebalance.call_count == 2
        assert engine.agents["a"].target == "l"
        assert any(c.reason in ("event_capacity","event_nearest") and c.new_exit_id=="l"
                   for c in engine.target_changes)
        engine.cancel()


def test_legacy_scenario_input_hash_omits_new_event_default():
    scenario = replace(event_scene((ExitEvent("close","r",0.),)),schema_version="2.0")
    raw = to_dict(scenario)
    raw["events"][0].pop("action")
    config = ContinuousConfig()
    assert canonical_hash(input_payload(scenario,config)) == canonical_hash({"scenario":raw,
        "config":{key:value for key,value in to_dict(config).items() if key!="strategy_params"}})
    assert scenario_from_dict(raw) == scenario
    with pytest.raises(ValueError,match="2.1"):
        scenario_from_dict({**raw,"events":[{**raw["events"][0],"action":"open"}]})


def test_empty_profile_cannot_be_calibrated():
    with pytest.raises(ValueError,match="没有可移动"):
        calibrate(population=())


def test_mixed_results_ignore_storage_order_and_snapshot_frequency():
    scenario = scene(); config = config_for(scenario)
    first = run_continuous_headless(scenario,config)
    reversed_scene = replace(scenario, agents=tuple(reversed(scenario.agents)))
    engine = initialize_continuous(reversed_scene,config)
    while not engine.finished:
        engine.snapshot(); engine.snapshot()
        engine.step()
    assert first.logical_digest == engine.result().logical_digest


def test_closed_exit_geometry_blocks_routes_until_reopen():
    scenario = event_scene((ExitEvent("close","r",0.),ExitEvent("open","r",.1,"open")))
    engine = initialize_continuous(scenario)
    engine.step()
    assert engine.geometry.route((2.,2.5),.200001,"r")[0] is None
    assert engine.snapshot().open_exit_ids == ()
    for _ in range(5): engine.step()
    assert engine.geometry.route((2.,2.5),.200001,"r")[0] is not None
    assert engine.snapshot().open_exit_ids == ("r",)
    engine.cancel()


def test_new_event_log_rejects_inconsistent_final_open_state():
    from safeflow.continuous.engine import logical_digest
    result = run_continuous_headless(event_scene((ExitEvent("close","r",0.),)))
    altered = replace(result,final_snapshot=replace(result.final_snapshot,open_exit_ids=("r",)))
    altered = replace(altered,logical_digest=logical_digest(altered))
    with pytest.raises(ValueError,match="最终出口状态"):
        result_from_dict(loads(dumps(altered)))


def test_previous_0_6_2_result_still_verifies():
    from pathlib import Path
    raw = loads((Path(__file__).parent/"fixtures/continuous-0.6.2-result.json").read_text(encoding="utf-8"))
    assert result_from_dict(raw).logical_digest == raw["logical_digest"]


def test_stationary_body_in_sealed_compartment_is_preserved_as_an_obstacle():
    from safeflow.continuous import Rectangle
    scenario = replace(scene(), walls=(Rectangle(3.5,0.,4.5,6.),), exits=(scene().exits[0],),
        agents=(AgentInit("mobile",2.,2.5),AgentInit("stationary",6.,2.5,0.,.3)))
    result = run_continuous_headless(scenario,config_for(scenario))
    assert result.status == "trapped"
    assert result.metrics.evacuated_count == 1 and result.metrics.remaining_count == 1
    assert result.final_snapshot.active_positions[0].x_m == 6.
    assert result.final_snapshot.active_positions[0].target_exit_id is None
