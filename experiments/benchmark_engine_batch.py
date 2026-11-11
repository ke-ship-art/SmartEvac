"""Serial complete-run benchmarks and a bounded step profile for a selected engine snapshot."""

import argparse
import cProfile
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import platform
import pstats
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine-root", type=Path, default=ROOT)
    parser.add_argument("--references", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=2)
    args = parser.parse_args()
    if not 1 <= args.repeats <= 5:
        raise ValueError("重复次数应在 1—5 之间")
    sys.path.insert(0, str(args.engine_root.resolve() / "src"))
    from safeflow.application.experiment import atomic_write, implementation_hash
    from safeflow.continuous import initialize_continuous
    from safeflow.continuous.codec import result_from_dict
    from safeflow.storage.codec import dumps, loads
    references = args.references.resolve()
    with zipfile.ZipFile(references / "experiments/engine-hardening/raw-results.zip") as archive:
        names = ("runs/room-100.json", "runs/classroom-200-B-v2.json", "runs/auditorium-300-nearest.json")
        cases = [(name, result_from_dict(loads(archive.read(name).decode("utf-8")))) for name in names]
    code_hash = implementation_hash()
    args.output.mkdir(parents=True, exist_ok=True)
    report = {"source_hash": code_hash, "started_at_utc": datetime.now(timezone.utc).isoformat(),
              "python": platform.python_version(), "platform": platform.platform(),
              "timing_scope": "initialization and all steps, input parsing and result serialization excluded",
              "execution": "serial full runs; no other simulation batch scheduled", "cases": [], "complete": False}
    for repeat in range(args.repeats):
        for name, reference in cases:
            start = time.perf_counter()
            engine = initialize_continuous(reference.scenario, reference.config)
            while not engine.finished:
                engine.step()
            elapsed = time.perf_counter() - start
            result = engine.result()
            if result.status != "completed" or implementation_hash() != code_hash:
                raise RuntimeError("基准未完成或源码在测量中发生变化")
            row = {"case": name, "repeat": repeat + 1, "population": len(result.scenario.agents),
                   "wall_seconds": elapsed, "simulation_seconds": result.step_index * result.config.dt_s,
                   "real_time_factor": result.step_index * result.config.dt_s / elapsed,
                   "logical_digest": result.logical_digest, "status": result.status}
            report["cases"].append(row)
            atomic_write(args.output / "benchmark.json", dumps(report))
            print(json.dumps(row), flush=True)
    _, reference = cases[1]
    engine = initialize_continuous(reference.scenario, reference.config)
    profiler = cProfile.Profile()
    profiler.enable()
    for _ in range(500):
        if engine.finished:
            break
        engine.step()
    profiler.disable()
    buffer = io.StringIO()
    pstats.Stats(profiler, stream=buffer).strip_dirs().sort_stats("cumulative").print_stats(30)
    atomic_write(args.output / "profile.txt", buffer.getvalue())
    report["complete"] = True
    report["profile_steps"] = engine.step_index
    report["ended_at_utc"] = datetime.now(timezone.utc).isoformat()
    atomic_write(args.output / "benchmark.json", dumps(report))


if __name__ == "__main__":
    main()
