"""Prepare the demonstration presets once for the current engine and inputs."""

import os
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from demo_support import load_inputs
from demo_trajectory import generate_trajectory, load_trajectory, trajectory_key
from safeflow.storage.codec import dumps

PRESETS = ("classroom-200.json", "interface-check/scenario.json", "narrow-three-regression.json",
           "bottleneck-100.json", "auditorium-300.json", "three-exit-closure.json", "reaction-delay-8.json",
           "mixed-population-12.json", "exit-cycles-12.json", "mixed-stationary-13.json")


def prepare(job):
    filename, policy = job
    scenario, config = load_inputs(ROOT / "scenarios/continuous" / filename,
                                   ROOT / "scenarios/continuous/demo-config.json", policy)
    folder = ROOT / "scenarios/continuous/playback" / trajectory_key(scenario, config)
    start = time.monotonic()
    trace = load_trajectory(folder, scenario, config)
    reused = trace is not None
    if trace is None:
        trace = generate_trajectory(scenario, config, folder)
    return {"scenario": filename, "policy": policy, "reused": reused, "status": trace.result.status,
            "t100_s": trace.result.metrics.t100_s, "logical_digest": trace.result.logical_digest,
            "seconds": time.monotonic() - start}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    if not 1 <= args.workers <= 14:
        raise ValueError("计算进程数应在 1—14 之间")
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(prepare, (filename, policy))
                   for filename in PRESETS for policy in ("B-v2", "nearest")]
        for future in as_completed(futures):
            print(dumps(future.result()), flush=True)


if __name__ == "__main__":
    main()
