"""Regression checks for paired statistics and retained incomplete samples."""

from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pytest
pytest.importorskip("jupedsim")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments"))

from engine_campaign import DecisionLog, assess, execute, recipe_hash, result_row
from collect_engine_campaign import verify_research_decision
from analyze_engine_campaign import capacity_comparisons
from safeflow.application.experiment import implementation_hash
from safeflow.continuous import AgentInit, ContinuousConfig, ContinuousScenario, Exit, initialize_continuous
from safeflow.storage.codec import dumps, loads


def row(seed, variant, time_s, status="completed"):
    return {"condition_id": "test", "seed": seed, "variant": variant, "status": status,
            "t95_s": time_s, "t100_s": time_s, "mean_switches": 0., "p95_switches": 0}


def test_paired_statistics_use_mean_of_pairwise_ratios():
    rows = [row(1, "A", 10.), row(2, "A", 100.), row(1, "B", 20.), row(2, "B", 100.)]
    result = assess(rows, "B")
    assert result["conditions"][0]["t100_s_mean_relative"] == .5
    assert not result["passed"]


def test_capacity_report_uses_paired_ratios():
    rows = [row(seed, variant, value)
            for seed, base, candidate in ((1, 10., 20.), (2, 100., 100.))
            for variant, value in (("capacity", base), ("capacity-safe", base), ("B-v2", candidate))]
    comparisons = capacity_comparisons(rows)
    assert len(comparisons) == 2
    assert all(item["t100_s_mean_relative"] == .5 for item in comparisons)


def test_capacity_report_retains_incomplete_pairs():
    rows = [row(1, "capacity", 10.), row(1, "capacity-safe", 10.), row(1, "B-v2", None, "timeout")]
    comparison = capacity_comparisons(rows)[0]
    assert comparison["sample_count"] == 1
    assert not comparison["all_completed"]
    assert comparison["t100_s_valid_n"] == 0
    assert comparison["t100_s_mean_relative"] is None


def test_incomplete_samples_prevent_a_passing_claim():
    rows = [row(1, "A", 10.), row(2, "A", 10.), row(1, "B", 8.), row(2, "B", None, "timeout")]
    result = assess(rows, "B", bootstrap=True)
    assert not result["passed"]
    assert result["conditions"][0]["sample_count"] == 2
    assert result["conditions"][0]["t100_s_valid_n"] == 1
    assert not result["conditions"][0]["completed_pairs"]


@pytest.mark.parametrize("changed", (None, "selection", "decision"))
def test_release_decision_is_rechecked_against_saved_pairs(tmp_path, changed):
    rows = [row(1, "A", 10.), row(1, "p00", 20.)]
    selection = [assess(rows, "p00")]
    decision = {"recommended": "nearest", "candidate_passed": False,
                "reason": "no candidate passed development gates; holdout unopened"}
    if changed == "selection":
        selection[0]["passed"] = True
    if changed == "decision":
        decision["recommended"] = "B-v2"
        decision["candidate_passed"] = True
    (tmp_path / "parameter-selection.json").write_text(dumps(selection), encoding="utf-8")
    manifests = {"scan": {"variants": [("A", "nearest", {}), ("p00", "B-v2", {})]}}
    if changed:
        with pytest.raises(ValueError, match="不一致"):
            verify_research_decision(tmp_path, {}, {"scan": rows}, manifests, decision)
    else:
        assert verify_research_decision(tmp_path, {}, {"scan": rows}, manifests, decision)


def test_bootstrap_is_fixed_and_does_not_mutate_rows():
    rows = [row(seed, variant, 10. if variant == "A" else 9. + seed * .01)
            for seed in range(5) for variant in ("A", "B")]
    original = deepcopy(rows)
    assert assess(rows, "B", bootstrap=True) == assess(rows, "B", bootstrap=True)
    assert rows == original


@pytest.mark.parametrize("winerror", (5, 32, 33))
def test_campaign_launcher_retries_transient_file_sharing(winerror):
    import run_engine_campaign
    error = PermissionError("transient sharing")
    error.winerror = winerror
    with patch.object(run_engine_campaign, "atomic_write", side_effect=[error, None]) as writer:
        with patch.object(run_engine_campaign.time, "sleep"):
            run_engine_campaign.retry_atomic_write("progress.json", "unchanged")
    assert writer.call_count == 2
    assert writer.call_args_list[0] == writer.call_args_list[1]


def test_campaign_launcher_preserves_other_permission_failures():
    import run_engine_campaign
    error = PermissionError("other failure")
    error.winerror = 13
    with patch.object(run_engine_campaign, "atomic_write", side_effect=error) as writer:
        with pytest.raises(PermissionError):
            run_engine_campaign.retry_atomic_write("progress.json", "unchanged")
    assert writer.call_count == 1


def test_resume_retains_the_cancelled_attempt():
    cache = Path(__file__).resolve().parents[1] / ".cache"
    cache.mkdir(exist_ok=True)
    scene = ContinuousScenario("test", "test", 4., 4., (), (Exit("r", "right", 1., 3.),), (AgentInit("a", 1., 2.),))
    config = ContinuousConfig(max_steps=1)
    engine = initialize_continuous(scene, config)
    engine.cancel()
    cancelled = engine.result()
    with TemporaryDirectory(dir=cache) as temporary:
        folder = Path(temporary)
        scenario_path = folder / "scene.json"
        scenario_path.write_text(dumps(scene), encoding="utf-8")
        path = folder / "run.json"
        job = {"source_hash": implementation_hash(), "recipe_hash": recipe_hash(), "input_path": str(scenario_path),
               "calibration": "test-only", "policy": "nearest", "values": {}, "case": {"condition_id": "test", "horizon_s": .02},
               "seed": 0, "variant": "A", "result_path": str(path), "cache_dir": str(folder / "cache"),
               "cancel_path": str(folder / "CANCEL"), "diagnostics": False}
        path.write_text(dumps(cancelled), encoding="utf-8")
        path.with_suffix(".meta.json").write_text(dumps(result_row(job, cancelled, 0.)), encoding="utf-8")
        with patch("engine_campaign.read_calibration", return_value=None), patch("engine_campaign.job_config", return_value=config):
            result = execute(job)
        attempts = list((folder / "attempts").glob("*.json"))
        saved = next(p for p in attempts if not p.name.endswith(".meta.json"))
        assert loads(saved.read_text(encoding="utf-8"))["logical_digest"] == cancelled.logical_digest
        assert result["status"] == "timeout"
        assert loads(path.read_text(encoding="utf-8"))["status"] == "timeout"


def test_decision_only_logging_preserves_motion_and_records_evaluations():
    from test_exit_policies import config_for, small_scene
    from dataclasses import replace
    from safeflow.continuous import run_continuous_headless
    scene = small_scene()
    scene = replace(scene, agents=tuple(replace(agent, x_m=5.) for agent in scene.agents))
    config = config_for(scene, "B-v2")
    config = replace(config, strategy_params=replace(config.strategy_params, cohorts=1, max_congestion_switches=0))
    recorder = DecisionLog()
    first = run_continuous_headless(scene, config, diagnostics=recorder)
    second = run_continuous_headless(scene, config)
    assert first.logical_digest == second.logical_digest
    assert recorder.decisions
    assert not recorder.assignments
    assert all(not row["accepted"] for row in recorder.decisions)


def test_demo_smoke_cannot_pass_after_a_backend_error():
    import importlib.util
    path = Path(__file__).resolve().parents[1] / "scripts/demo.py"
    spec = importlib.util.spec_from_file_location("engine_demo_test", path)
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)
    scene = ContinuousScenario("speed", "speed", 40., 4., (), (Exit("r", "right", 1., 3.),), (AgentInit("a", 1., 2., 1.3),))
    engine = initialize_continuous(scene)
    with patch("safeflow.continuous.initialize_continuous", return_value=engine), patch.object(engine.backend, "step", side_effect=RuntimeError("injected")):
        with pytest.raises(RuntimeError, match="速度核对未完成"):
            demo.continuous_demo(True)
