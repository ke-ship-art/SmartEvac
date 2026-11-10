"""Reproduce speed checks and 100/200/300-person continuous-model evidence."""

import argparse
import json
import platform
import sys
import time
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from safeflow.application.experiment import atomic_write, implementation_hash
from safeflow.application.scenarios import make_condition
from safeflow.continuous import (
    AgentInit, ContinuousConfig, ContinuousScenario, Exit,
    from_grid_scenario, initialize_continuous, run_continuous_headless,
)
from safeflow.continuous.codec import scenario_from_dict
from safeflow.continuous.models import MODEL_VERSION
from safeflow.storage.codec import dumps, loads


def verify(output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    code_hash = implementation_hash()
    speed_checks = []
    for speed in (0.6, 1.0, 1.3, 1.5, 2.0):
        scene = ContinuousScenario(
            "speed", "自由行走", 40.0, 4.0, (), (Exit("e1", "right", 1.0, 3.0),),
            (AgentInit("a", 1.0, 2.0, speed),),
        )
        engine = initialize_continuous(scene)
        for _ in range(round(5 / engine.config.dt_s)):
            engine.step()
        position = engine.snapshot().active_positions[0]
        measured = (position.x_m - 1.0) / 5
        assert abs(measured - speed) < 1e-8
        speed_checks.append({"desired_m_s": speed, "measured_m_s": measured, "duration_s": 5.0})
    cases = [
        {"condition_id": f"room-{count}", "layout": "auditorium", "population": count}
        for count in (100, 200, 300)
    ] + [
        {"condition_id": "classroom-200", "layout": "classroom", "population": 200},
        {"condition_id": "bottleneck-100", "layout": "bottleneck", "bottleneck_width": 1, "population": 100},
        {"condition_id": "event-100", "layout": "auditorium", "population": 100,
         "event_comparison": True, "close_exit": True},
    ]
    cases += [
        {"condition_id": f"room-100-seed-{seed}", "layout": "auditorium", "population": 100, "seed": seed}
        for seed in (1, 2)
    ]
    cases += [
        {"condition_id": f"bottleneck-100-seed-{seed}", "layout": "bottleneck", "bottleneck_width": 1,
         "population": 100, "seed": seed}
        for seed in (1, 2)
    ]
    cases.insert(0, {"condition_id": "narrow-three-regression", "population": 3,
                     "scenario_file": "scenarios/continuous/narrow-three-regression.json"})
    cases += [{"condition_id": name, "population": population, "seed": 10024,
               "scenario_file": f"scenarios/continuous/{name}.json"}
              for name, population in (("corner-left-regression", 1), ("corner-right-regression", 1),
                                       ("corner-left-200", 200), ("corner-right-200", 200))]
    summary = []
    reference = None
    for case in cases:
        if "scenario_file" in case:
            scene = scenario_from_dict(loads((ROOT / case["scenario_file"]).read_text(encoding="utf-8")))
        else:
            scene = from_grid_scenario(make_condition(case, case.get("seed", 0)))
        start = time.perf_counter()
        engine = initialize_continuous(scene)
        while not engine.finished:
            engine.step()
            if engine.step_index % 500 == 0:
                snapshot = engine.snapshot()
                atomic_write(output / "progress.json", dumps({
                    "case": case["condition_id"], "step_index": engine.step_index,
                    "time_s": snapshot.time_s, "remaining_count": len(snapshot.active_positions),
                    "wall_seconds": time.perf_counter() - start,
                }))
        result = engine.result()
        if case["condition_id"] == "room-100":
            reference = result
        elapsed = time.perf_counter() - start
        atomic_write(output / f"{case['condition_id']}.json", dumps(result))
        row = {
            "case": case["condition_id"], "population": case["population"], "seed": case.get("seed", 0),
            "scenario_file": case.get("scenario_file"),
            "status": result.status, "remaining_count": result.metrics.remaining_count,
            "t95_s": result.metrics.t95_s, "t100_s": result.metrics.t100_s,
            "wall_seconds": elapsed, "contact_corrections": result.metrics.contact_corrections,
            "logical_digest": result.logical_digest,
            "navigation_yields": result.metrics.navigation_yields,
        }
        summary.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        atomic_write(output / "verification.json", dumps({
            "implementation_hash": code_hash, "speed_checks": speed_checks, "cases": summary,
            "complete": False,
        }))
    repeat = run_continuous_headless(replace(reference.scenario, agents=tuple(reversed(reference.scenario.agents))))
    atomic_write(output / "repeat-100.json", dumps(repeat))
    repeat_matches = repeat.logical_digest == reference.logical_digest
    assert implementation_hash() == code_hash, "Source changed during verification"
    document = {
        "implementation_hash": code_hash, "model": MODEL_VERSION,
        "backend": "JuPedSim 1.4.2 CFSM-v2", "speed_checks": speed_checks,
        "platform": platform.platform(), "processor": platform.processor(),
        "repeat_and_permutation_match": repeat_matches,
        "repeat_logical_digest": repeat.logical_digest,
        "cases": summary, "complete": all(row["status"] == "completed" for row in summary),
    }
    atomic_write(output / "verification.json", dumps(document))
    if not document["complete"]:
        raise RuntimeError("存在未完成的压力场景，需查看原始结果与终止原因")
    if not repeat_matches:
        raise RuntimeError("百人重复与人员表排列检查未通过")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default=str(ROOT / "experiments/output/continuous-v3"))
    verify(parser.parse_args().output)
