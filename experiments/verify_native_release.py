"""Compare complete recorded trajectories with a frozen delivery and build current references."""

import argparse
import hashlib
import json
from pathlib import Path
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

import numpy as np
from demo_support import load_inputs
from demo_trajectory import load_trajectory, trajectory_key
from prepare_demo_playback import PRESETS
from safeflow.application.experiment import atomic_write, implementation_hash
from safeflow.continuous import run_continuous_headless
from safeflow.continuous.codec import result_from_dict
from safeflow.storage.codec import dumps, loads
from safeflow.storage.models import to_dict


def compare_result(old, current):
    for field in ("status", "termination_reason", "step_index", "metrics", "exit_events", "event_log",
                  "series", "heatmap", "initial_targets", "target_changes", "agent_summaries"):
        if old[field] != current[field]:
            raise ValueError(f"新旧版本的物理结果不一致 {field}")
    before, after = dict(old["final_snapshot"]), dict(current["final_snapshot"])
    before.pop("run_id")
    after.pop("run_id")
    if before != after:
        raise ValueError("新旧版本的最终快照不一致")


def verify(baseline_root, output):
    code_hash = implementation_hash()
    baseline_root, output = Path(baseline_root), Path(output)
    old_traces = {}
    for path in (baseline_root / "scenarios/continuous/playback").glob("*/manifest.json"):
        manifest = loads(path.read_text(encoding="utf-8"))
        key = (manifest["result"]["scenario"]["scenario_id"], manifest["result"]["config"]["exit_policy"])
        if key in old_traces:
            raise ValueError("冻结轨迹索引存在重复场景")
        old_traces[key] = (path.parent, manifest)
    references, rows = {}, []
    for filename in PRESETS:
        for policy in ("B-v2", "nearest"):
            scenario, config = load_inputs(ROOT / "scenarios/continuous" / filename,
                                           ROOT / "scenarios/continuous/demo-config.json", policy)
            trace = load_trajectory(ROOT / "scenarios/continuous/playback" / trajectory_key(scenario, config), scenario, config)
            if trace is None:
                raise ValueError(f"缺少当前版本轨迹 {filename} {policy}")
            old_folder, old_manifest = old_traces[scenario.scenario_id, policy]
            old_path = old_folder / old_manifest["arrays"]
            if hashlib.sha256(old_path.read_bytes()).hexdigest() != old_manifest["arrays_sha256"]:
                raise ValueError("冻结轨迹数据摘要不一致")
            result_from_dict(old_manifest["result"])
            with np.load(old_path, allow_pickle=False) as arrays:
                if set(arrays.files) != set(trace.arrays):
                    raise ValueError("轨迹字段不一致")
                for name in arrays.files:
                    if not np.array_equal(arrays[name], trace.arrays[name], equal_nan=True):
                        raise ValueError(f"轨迹出现变化 {filename} {policy} {name}")
            current = to_dict(trace.result)
            compare_result(old_manifest["result"], current)
            name = filename.removesuffix(".json").replace("/scenario", "") + "-" + policy
            references[f"runs/{name}.json"] = current
            rows.append({"case": name, "population": len(scenario.agents), "status": trace.result.status,
                         "t100_s": trace.result.metrics.t100_s, "frames": trace.result.step_index + 1,
                         "all_recorded_arrays_equal": True, "baseline_digest": old_manifest["result"]["logical_digest"],
                         "logical_digest": trace.result.logical_digest})
    with zipfile.ZipFile(baseline_root / "experiments/second-batch/raw-results.zip") as archive:
        for name in ("room-100", "corner-left-regression", "corner-right-regression"):
            old = loads(archive.read(f"runs/{name}.json").decode("utf-8"))
            reference = result_from_dict(old)
            start = time.monotonic()
            result = run_continuous_headless(reference.scenario, reference.config)
            current = to_dict(result)
            compare_result(old, current)
            references[f"runs/{name}.json"] = current
            rows.append({"case": name, "status": result.status, "population": len(result.scenario.agents),
                         "t100_s": result.metrics.t100_s, "physical_result_equal": True,
                         "logical_digest": result.logical_digest, "wall_seconds": time.monotonic() - start})
    if implementation_hash() != code_hash:
        raise ValueError("验证期间引擎源码发生变化")
    output.mkdir(parents=True, exist_ok=True)
    temporary = output / "raw-results.zip.tmp"
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, result in sorted(references.items()):
            archive.writestr(name, dumps(result))
    temporary.replace(output / "raw-results.zip")
    report = {"implementation_hash": code_hash, "baseline_source_hash": "f905c84d3554a84efafffb23a5cb3e5c1f5c7d2aa69176d7ed18f5fd056bb76e",
              "program_version": "0.6.2-continuous", "model": "continuous-v3", "complete": True,
              "cases": rows, "reference_count": len(references),
              "fast_cases": ["runs/narrow-three-regression-nearest.json", "runs/three-exit-closure-B-v2.json", "runs/room-100.json"]}
    atomic_write(output / "verification.json", dumps(report))
    atomic_write(output / "evidence.json", dumps({"implementation_hash": code_hash,
                 "archive_sha256": hashlib.sha256((output / "raw-results.zip").read_bytes()).hexdigest(),
                 "fast_cases": report["fast_cases"], "reference_count": len(references)}))
    print(dumps(report), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "experiments/native-release")
    args = parser.parse_args()
    verify(args.baseline_root, args.output)
