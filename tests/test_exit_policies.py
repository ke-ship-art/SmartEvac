"""Policy clocks, calibrated inputs and diagnostic isolation regressions."""

from collections import Counter
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pytest
pytest.importorskip("jupedsim")

from safeflow.continuous import AgentInit, CloseEvent, ContinuousConfig, ContinuousScenario, Exit, Rectangle, ServiceRate, StrategyParams
from safeflow.continuous import initialize_continuous, run_continuous_headless
from safeflow.continuous.codec import result_from_dict
from safeflow.continuous.diagnostics import Diagnostics
from safeflow.continuous.policies import due, initial_capacity_assignment, motion_signature
from safeflow.storage.codec import dumps, loads


def small_scene():
    return ContinuousScenario("small", "small", 10., 6., (),
                              (Exit("l", "left", 1., 5.), Exit("r", "right", 1., 5.)),
                              tuple(AgentInit(f"a{i}", 2., 1.5 + i * .5) for i in range(6)))


def config_for(scene, policy):
    config = ContinuousConfig(exit_policy=policy)
    signature = motion_signature(config, 1., .2)
    rates = tuple(ServiceRate(e.exit_id, e.end_m - e.start_m, 1., "test-only", signature) for e in scene.exits)
    return replace(config, strategy_params=StrategyParams(service_rates=rates))


def test_aligned_staggering_cannot_switch_before_common_epoch():
    params = StrategyParams()
    starts = [next(i * .02 for i in range(1, 201) if due(i * .02, .02, f"a{n}", "C1", params))
              for n in range(50)]
    assert min(starts) >= 3.0
    assert max(starts) <= 3.76 + 1e-9
    assert len(set(starts)) == 4
    natural = [next(i * .02 for i in range(101, 201) if due(i * .02, .02, f"a{n}", "C1-natural", params))
               for n in range(50)]
    assert min(natural) < 3.0


def test_capacity_assignment_considers_distance_and_is_order_invariant():
    walks = {f"a{i}": {"l": 1., "r": 5.} for i in range(20)}
    first = initial_capacity_assignment(walks, {"l": 1., "r": 1.})
    second = initial_capacity_assignment(dict(reversed(list(walks.items()))), {"l": 1., "r": 1.})
    assert first == second
    assert 0 < Counter(first.values())["r"] < 20
    assert initial_capacity_assignment({"one": {"l": 1.}}, {"l": 1.}) == {"one": "l"}


def test_service_rate_signature_and_width_are_checked():
    scene = small_scene()
    config = config_for(scene, "B-v1")
    bad = replace(config.strategy_params.service_rates[0], motion_signature="wrong")
    with pytest.raises(ValueError):
        initialize_continuous(scene, replace(config, strategy_params=replace(config.strategy_params,
                              service_rates=(bad, config.strategy_params.service_rates[1]))))


def test_common_snapshot_and_rejected_switch_budget_are_recorded():
    scene = small_scene()
    config = config_for(scene, "B-v1")
    recorder = Diagnostics()
    engine = initialize_continuous(scene, config, diagnostics=recorder)
    engine.step_index = 150
    walks = {key: {"l": 1., "r": 2.} for key in engine.agents}
    with patch.object(engine.policy, "walks", return_value=walks):
        engine.policy.update()
    assert {agent.target for agent in engine.agents.values()} == {"r"}
    assert all(row["accepted"] for row in recorder.decisions)
    config = config_for(scene, "B-v2")
    config = replace(config, strategy_params=replace(config.strategy_params, cohorts=1))
    recorder = Diagnostics()
    engine = initialize_continuous(scene, config, diagnostics=recorder)
    for agent in engine.agents.values():
        agent.target = "l"
    engine.policy.switches["a5"] = 2
    engine.step_index = 150
    with patch.object(engine.policy, "walks", return_value=walks):
        engine.policy.update()
    assert any(row["agent_id"] == "a5" and row["reason"] == "switch_budget" and not row["accepted"]
               for row in recorder.decisions)


def test_diagnostics_are_observational_and_empty_logs_have_headers():
    scene = small_scene()
    recorder = Diagnostics()
    first = run_continuous_headless(scene, diagnostics=recorder)
    second = run_continuous_headless(scene)
    assert first.logical_digest == second.logical_digest
    assert result_from_dict(loads(dumps(first))) == first
    cache = Path(__file__).resolve().parents[1] / ".cache"
    cache.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=cache) as directory:
        recorder.write(directory, first)
        assert Path(directory, "switch_events.csv").read_text(encoding="utf-8").startswith("agent_id,step")


def test_previous_continuous_v2_result_still_verifies():
    path = Path(__file__).parent / "fixtures/continuous-v2-result.json"
    data = loads(path.read_text(encoding="utf-8"))
    assert result_from_dict(data).logical_digest == data["logical_digest"]


def test_single_exit_policies_have_identical_physical_results():
    scene = replace(small_scene(), exits=(small_scene().exits[0],))
    baseline = run_continuous_headless(scene)
    for policy in ("capacity", "capacity-safe", "B-v1", "C1", "C2", "C3", "B-v2"):
        result = run_continuous_headless(scene, config_for(scene, policy))
        assert result.metrics == baseline.metrics
        assert result.exit_events == baseline.exit_events
        assert result.series == baseline.series
        assert result.agent_summaries == baseline.agent_summaries


def test_safe_capacity_initialization_matches_adaptive_initialization():
    scene = small_scene()
    first = initialize_continuous(scene, config_for(scene, "capacity-safe"))
    second = initialize_continuous(scene, config_for(scene, "B-v2"))
    assert first.initial_targets == second.initial_targets


def test_capacity_rejects_unreachable_initial_people_consistently():
    scene = replace(small_scene(), walls=(Rectangle(3., 0., 4., 6.), Rectangle(0., 4.5, 3., 5.)),
                    exits=(Exit("r1", "right", 1., 2.), Exit("r2", "right", 3., 5.)))
    for policy in ("capacity", "capacity-safe", "B-v2"):
        with pytest.raises(ValueError, match="初始人员无法"):
            initialize_continuous(scene, config_for(scene, policy))


def test_region_observations_report_actual_free_area():
    scene = small_scene()
    recorder = Diagnostics(regions=(("left_half", Rectangle(0., 0., 5., 6.)),))
    engine = initialize_continuous(scene, diagnostics=recorder)
    row = next(row for row in recorder.regions if row["region"] == "left_half")
    assert row["population"] == 6
    assert row["area_m2"] == 30.
    assert row["density_per_m2"] == .2
    engine.cancel()


def test_adaptive_policy_preserves_event_accounting_and_order():
    scene = replace(small_scene(), events=(CloseEvent("close-left", "l", .4),))
    config = config_for(scene, "B-v2")
    recorder = Diagnostics()
    first = run_continuous_headless(scene, config, diagnostics=recorder)
    second = run_continuous_headless(replace(scene, agents=tuple(reversed(scene.agents))), config)
    assert first.logical_digest == second.logical_digest
    assert first.status == "completed"
    assert first.event_log[0].status == "applied"
    assert sum(a.forced_reselections for a in first.agent_summaries) > 0
    assert all(change.reason in ("congestion", "unreachable") for change in first.target_changes)


def test_narrow_passage_reversal_is_rejected_and_logged():
    scene = small_scene()
    config = config_for(scene, "B-v2")
    config = replace(config, strategy_params=replace(config.strategy_params, cohorts=1))
    recorder = Diagnostics()
    engine = initialize_continuous(scene, config, diagnostics=recorder)
    for agent in engine.agents.values():
        agent.target = "l"
        agent.waypoint = engine.geometry.route(agent.position, agent.init.radius_m + 1e-6, "l")[0]
    engine.step_index = 150
    walks = {key: {"l": 1., "r": 2.} for key in engine.agents}
    with patch.object(engine.policy, "walks", return_value=walks), patch.object(engine.geometry, "point_clear", return_value=False):
        engine.policy.update()
    assert any(row["reason"] == "passage_commitment" and not row["accepted"] for row in recorder.decisions)
    assert all(agent.target == "l" for agent in engine.agents.values())


def test_terminal_diagnostics_follow_the_committed_event_batch():
    scene = replace(small_scene(), agents=(AgentInit("a", .3, 2., 0.),),
                    events=(CloseEvent("a-left", "l", 0.), CloseEvent("b-right", "r", .02)))
    recorder = Diagnostics()
    result = run_continuous_headless(scene, ContinuousConfig(event_max_delay_s=.02), diagnostics=recorder)
    assert result.status == "error"
    assert [event.status for event in result.event_log] == ["failed", "applied"]
    terminal = {row["exit_id"]: row for row in recorder.exits if row["phase"] == "terminal"}
    assert terminal["l"]["open"]
    assert not terminal["r"]["open"]
