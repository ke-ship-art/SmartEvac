"""Measure route calls in identical 200-person policy evaluations."""

import argparse
from dataclasses import replace
from pathlib import Path
import statistics
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]
from demo_support import load_inputs
from safeflow.application.experiment import atomic_write, implementation_hash
from safeflow.continuous import initialize_continuous
from safeflow.storage.codec import dumps


def measure(full):
    scene, config = load_inputs(ROOT / "scenarios/continuous/classroom-200.json",
                                ROOT / "scenarios/continuous/demo-config.json", "B-v2")
    engine = initialize_continuous(scene, config)
    engine.step_index = round(6. / config.dt_s)
    calls = 0
    original_route = engine.geometry.route

    def route(*args):
        nonlocal calls
        calls += 1
        return original_route(*args)

    engine.geometry.route = route
    if full:
        original_walks = engine.policy.walks
        engine.policy.walks = lambda eligible=None: original_walks()
    start = time.perf_counter()
    engine.policy.update()
    elapsed = time.perf_counter() - start
    outcome = (tuple((key, agent.target) for key, agent in engine.agents.items()), tuple(engine.target_changes))
    return {"route_calls": calls, "seconds": elapsed}, outcome


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "docs/strategy-v2/route-benchmark.json")
    args = parser.parse_args()
    before, after = [], []
    for _ in range(5):
        baseline, expected = measure(True)
        optimized, actual = measure(False)
        if actual != expected:
            raise RuntimeError("路线优化改变了改道决定")
        before.append(baseline)
        after.append(optimized)
    report = {"source_hash": implementation_hash(), "population": 200, "evaluation_time_s": 6.,
              "scope": "one policy evaluation at fixed positions; initialization excluded",
              "repetitions": 5, "full_routes": before, "pruned_routes": after,
              "decisions_equal": True,
              "route_call_reduction_fraction": 1 - after[0]["route_calls"] / before[0]["route_calls"],
              "median_before_s": statistics.median(row["seconds"] for row in before),
              "median_after_s": statistics.median(row["seconds"] for row in after)}
    atomic_write(args.output, dumps(report))
    print(dumps(report))
