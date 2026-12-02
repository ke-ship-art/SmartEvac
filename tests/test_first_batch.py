"""Reaction-aware queue ordering, atomic closure allocation and optimized-mode guards."""

from collections import Counter
from dataclasses import replace
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import numpy as np
import pytest
pytest.importorskip("jupedsim")

from safeflow.continuous import AgentInit, CloseEvent, ContinuousConfig, ContinuousScenario, Exit, Rectangle
from safeflow.continuous import initialize_continuous, run_continuous_headless
from safeflow.continuous.diagnostics import Diagnostics
from test_exit_policies import config_for

ROOT = Path(__file__).resolve().parents[1]


def three_exit_scene():
    return ContinuousScenario(
        "three-exit-close", "三出口关闭后的分流", 20., 12., (),
        (Exit("l", "left", 5.5, 6.5), Exit("r", "right", 5.5, 6.5), Exit("t", "top", 9.5, 10.5)),
        tuple(AgentInit(f"a{i}", 10., 4. + i * .5) for i in range(8)),
        (CloseEvent("close-top", "t", 0.),),
    )


@pytest.mark.parametrize("elapsed,remaining", ((0., 20.), (5., 15.), (25., 0.)))
def test_arrival_prediction_keeps_remaining_reaction_separate_from_walking(elapsed, remaining):
    scene = replace(three_exit_scene(), agents=(AgentInit("late", 10., 6., reaction_time_s=20.),), events=())
    engine = initialize_continuous(scene, config_for(scene, "B-v2"))
    engine.step_index = round(elapsed / engine.config.dt_s)
    walking = {"late": {"l": 2., "r": 5.}}
    assert engine.policy.arrival_times(walking) == {"late": {"l": 2. + remaining, "r": 5. + remaining}}
    assert walking == {"late": {"l": 2., "r": 5.}}


def test_unreacted_person_does_not_precede_an_earlier_arrival_in_the_queue():
    scene = replace(three_exit_scene(), exits=three_exit_scene().exits[:2], events=(),
                    agents=(AgentInit("early", 10., 6.), AgentInit("late", 18., 6., reaction_time_s=20.)))
    config = config_for(scene, "B-v2")
    params = replace(config.strategy_params, cohorts=1,
                     service_rates=tuple(replace(rate, rate_per_s=.1 if rate.exit_id == "r" else 1.)
                                         for rate in config.strategy_params.service_rates))
    recorder = Diagnostics()
    engine = initialize_continuous(scene, replace(config, strategy_params=params), diagnostics=recorder)
    for agent in engine.agents.values():
        agent.target = "r"
    engine.step_index = 150
    walking = {"early": {"r": 2., "l": 5.}, "late": {"r": 1., "l": 4.}}
    with patch.object(engine.policy, "walks", return_value=walking):
        engine.policy.update()
    assert engine.agents["early"].target == "r"
    decisions = [row for row in recorder.decisions if row["agent_id"] == "early"]
    assert len(decisions) == 1
    assert decisions[0]["current_cost_s"] == 2.
    assert not decisions[0]["accepted"]


@pytest.mark.parametrize("policy", ("capacity", "capacity-safe", "B-v2"))
def test_capacity_initialization_uses_reaction_times(policy):
    scene = replace(three_exit_scene(), exits=(Exit("l", "left", 4., 8.), Exit("r", "right", 4., 8.)),
                    events=(), agents=tuple(AgentInit(f"a{i}", 12., 5. + i * .5) for i in range(3)))
    config = config_for(scene, policy)
    params = replace(config.strategy_params, service_rates=tuple(replace(rate, rate_per_s=.2)
                                                                 for rate in config.strategy_params.service_rates))
    immediate = initialize_continuous(scene, replace(config, strategy_params=params))
    delayed = replace(scene, agents=(*scene.agents[:2], replace(scene.agents[2], reaction_time_s=100.)))
    reacted = initialize_continuous(delayed, replace(config, strategy_params=params))
    assert immediate.initial_targets == {"a0": "r", "a1": "l", "a2": "r"}
    assert reacted.initial_targets == {"a0": "l", "a1": "r", "a2": "r"}


@pytest.mark.parametrize("policy", ("capacity", "capacity-safe", "B-v2"))
def test_closure_reallocates_among_two_surviving_exits_and_records_reasons(policy):
    scene = three_exit_scene()
    engine = initialize_continuous(scene, config_for(scene, policy))
    before = {key: agent.target for key, agent in engine.agents.items()}
    engine._process_events()
    assert engine.open_ids == {"l", "r"}
    assert engine.event_log["close-top"].status == "applied"
    counts = Counter(agent.target for agent in engine.agents.values())
    assert counts["l"] > 0 and counts["r"] > 0
    assert abs(counts["l"] - counts["r"]) <= 2
    assert any(change.reason == "event_capacity" for change in engine.target_changes)
    assert len({change.agent_id for change in engine.target_changes}) == len(engine.target_changes)
    for change in engine.target_changes:
        forced = before[change.agent_id] == "t"
        assert (change.reason == "unreachable") == forced
        assert engine.forced_reselections[change.agent_id] == int(forced)
    assert not any(engine.policy.switches.values())
    engine._assert_invariants()


@pytest.mark.parametrize("protection", ("near", "narrow", "recent"))
def test_event_capacity_preserves_committed_targets(protection):
    scene = three_exit_scene()
    if protection == "near":
        person = AgentInit("protected", .7, 6.)
    else:
        person = AgentInit("protected", 10., 6.)
    walls = (Rectangle(10.25, 4., 10.75, 8.),) if protection == "narrow" else ()
    scene = replace(scene, walls=walls, agents=(person, AgentInit("other", 8., 6.)))
    config = config_for(scene, "B-v2")
    params = replace(config.strategy_params, service_rates=tuple(
        replace(rate, rate_per_s=.01 if rate.exit_id == "l" else 10.) for rate in config.strategy_params.service_rates))
    engine = initialize_continuous(scene, replace(config, strategy_params=params))
    agent = engine.agents["protected"]
    agent.target = "l"
    agent.waypoint = engine.geometry.route(agent.position, agent.init.radius_m + 1e-6, "l")[0]
    if protection == "recent":
        engine.policy.switches["protected"] = 1
        engine.policy.last_switch["protected"] = 0.
    engine._process_events()
    assert engine.agents["protected"].target == "l"
    assert not any(change.agent_id == "protected" for change in engine.target_changes)


def test_pending_closure_does_not_reallocate_until_applied():
    scene = replace(three_exit_scene(), agents=(AgentInit("portal", 10., .05), AgentInit("other", 8., 6.)))
    engine = initialize_continuous(scene, config_for(scene, "B-v2"))
    before = tuple((key, agent.target) for key, agent in engine.agents.items())
    engine._process_events()
    assert "t" in engine.open_ids
    assert tuple((key, agent.target) for key, agent in engine.agents.items()) == before
    assert not engine.target_changes
    engine.agents["portal"].position = np.array((10., 3.))
    engine.step_index = 50
    engine._process_events()
    assert "t" not in engine.open_ids
    assert engine.event_log["close-top"].actual_time_s == 1.


def test_simultaneous_closures_commit_one_capacity_batch():
    scene = replace(three_exit_scene(), exits=(*three_exit_scene().exits, Exit("b", "bottom", 9.5, 10.5)),
                    events=(CloseEvent("close-top", "t", 0.), CloseEvent("close-left", "l", 0.)))
    engine = initialize_continuous(scene, config_for(scene, "B-v2"))
    with patch.object(engine.policy, "initialize", wraps=engine.policy.initialize) as assign:
        engine._process_events()
    assert assign.call_count == 1
    assert engine.open_ids == {"r", "b"}
    assert all(agent.target in engine.open_ids for agent in engine.agents.values())


def test_closure_and_population_order_are_reproducible():
    scene = three_exit_scene()
    config = config_for(scene, "B-v2")
    first = run_continuous_headless(scene, config)
    second = run_continuous_headless(replace(scene, agents=tuple(reversed(scene.agents))), config)
    assert first.status == second.status == "completed"
    assert first.logical_digest == second.logical_digest
    assert any(change.reason == "event_capacity" for change in first.target_changes)


def test_closing_every_exit_preserves_people_and_null_completion_metrics():
    scene = three_exit_scene()
    scene = replace(scene, events=tuple(CloseEvent("close-" + exit_.exit_id, exit_.exit_id, 0.)
                                       for exit_ in scene.exits))
    result = run_continuous_headless(scene, config_for(scene, "B-v2"))
    assert result.status == "trapped"
    assert result.metrics.remaining_count == len(scene.agents)
    assert result.metrics.t95_s is None and result.metrics.t100_s is None
    assert sum(person.forced_reselections for person in result.agent_summaries) == len(scene.agents)
    assert all(change.reason == "unreachable" for change in result.target_changes)


def test_event_reallocation_starts_a_cooldown_without_spending_periodic_switch_budget():
    scene = three_exit_scene()
    engine = initialize_continuous(scene, config_for(scene, "B-v2"))
    engine.step_index = 50
    engine._process_events()
    assert any(change.reason == "event_capacity" for change in engine.target_changes)
    for change in engine.target_changes:
        assert engine.policy.last_switch[change.agent_id] == 1.
        assert engine.policy.switches[change.agent_id] == 0


@pytest.mark.parametrize("fault", ("population_conservation", "overlapping_agents", "duplicate_departure",
                                  "agent_in_wall", "agent_in_closed_exit", "diagnostic_population_conservation"))
def test_remaining_runtime_checks_survive_optimized_python(fault):
    code = '''
from dataclasses import replace
from collections import Counter
from unittest.mock import patch
from safeflow import initialize
from safeflow.application.scenarios import verification_scene
from safeflow.storage.models import AgentInit, ExitRecord
from safeflow.continuous import AgentInit as Person, ContinuousScenario, Exit, initialize_continuous
from safeflow.continuous.diagnostics import Diagnostics
fault = FAULT
scene = verification_scene()
engine = initialize(replace(scene, agents=(AgentInit("a",1,1,2.),AgentInit("b",1,2,2.))))
if fault == "population_conservation":
    engine._agents.pop("a")
elif fault == "overlapping_agents":
    engine._agents["b"].y = 1
elif fault == "duplicate_departure":
    engine._agents.clear()
    engine._metrics.exit_events[:] = [ExitRecord("a","e1",1,.25),ExitRecord("a","e1",1,.25)]
elif fault == "agent_in_wall":
    engine._agents["a"].x = 0
elif fault == "agent_in_closed_exit":
    engine._agents["a"].y = 0
    engine._open.clear()
else:
    scene = ContinuousScenario("diag","diag",10.,6.,(),(Exit("r","right",1.,5.),),(Person("a",2.,2.),))
    continuous = initialize_continuous(scene)
try:
    if fault == "diagnostic_population_conservation":
        with patch("safeflow.continuous.diagnostics.Counter",return_value=Counter()):
            Diagnostics().sample(continuous)
    else:
        engine._assert_invariants()
except RuntimeError as error:
    if str(error) != fault:
        raise
else:
    raise SystemExit("Optimized Python omitted runtime validation")
'''.replace("FAULT", repr(fault))
    extra_py = os.environ.get("PYTHONPATH", "")
    py_path = os.pathsep.join([str(ROOT / "src"), *(p for p in [extra_py] if p)])
    result = subprocess.run([sys.executable, "-O", "-c", code], cwd=ROOT,
                            env={**os.environ, "PYTHONPATH": py_path},
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr or result.stdout
