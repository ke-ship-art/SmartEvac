"""Verify first-batch trajectories, event accounting and portable reference results."""

import argparse
from collections import Counter
import hashlib
from pathlib import Path
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts"), str(ROOT / "experiments")]

import numpy as np
from demo_support import load_inputs
from demo_trajectory import load_trajectory, trajectory_key
from prepare_demo_playback import PRESETS
from verify_engine_revision import compare_result
from safeflow.application.experiment import atomic_write, implementation_hash
from safeflow.continuous import run_continuous_headless
from safeflow.continuous.codec import result_from_dict
from safeflow.storage.codec import dumps, loads
from safeflow.storage.models import to_dict


def check_accounting(result):
    counts = Counter(change.reason for change in result.target_changes)
    if set(counts) - {"congestion", "unreachable", "event_capacity"}:
        raise ValueError("存在未登记的目标变更原因")
    if counts["unreachable"] != sum(agent.forced_reselections for agent in result.agent_summaries):
        raise ValueError("强制重选计数与逐人记录不一致")
    if counts["congestion"] != sum(agent.congestion_switches for agent in result.agent_summaries):
        raise ValueError("周期改道计数与逐人记录不一致")
    return {reason: counts[reason] for reason in ("congestion", "unreachable", "event_capacity")}


def verify(baseline_root, output):
    baseline_root, output = Path(baseline_root), Path(output)
    code_hash = implementation_hash()
    baseline_release = loads((baseline_root / "docs/engine-release-status.json").read_text(encoding="utf-8"))
    old_traces = {}
    for path in (baseline_root / "scenarios/continuous/playback").glob("*/manifest.json"):
        manifest = loads(path.read_text(encoding="utf-8"))
        result = manifest["result"]
        key = (result["scenario"]["scenario_id"], result["config"]["exit_policy"])
        if key in old_traces:
            raise ValueError("基线轨迹存在重复场景")
        old_traces[key] = path.parent, manifest
    rows, references, matched = [], {}, set()
    for filename in PRESETS:
        for policy in ("B-v2", "nearest"):
            scenario, config = load_inputs(ROOT / "scenarios/continuous" / filename,
                                           ROOT / "scenarios/continuous/demo-config.json", policy)
            trace = load_trajectory(ROOT / "scenarios/continuous/playback" / trajectory_key(scenario, config), scenario, config)
            if trace is None:
                raise ValueError(f"缺少新版轨迹 {filename} {policy}")
            result = trace.result
            if result.status != "completed" or result.metrics.remaining_count:
                raise ValueError(f"演示用例未全部离场 {filename} {policy}")
            name = filename.removesuffix(".json").replace("/scenario", "") + "-" + policy
            row = {"case": name, "status": result.status, "population": len(scenario.agents),
                   "t100_s": result.metrics.t100_s, "frames": result.step_index + 1,
                   "logical_digest": result.logical_digest, "target_changes": check_accounting(result)}
            key = scenario.scenario_id, policy
            if key in old_traces:
                folder, manifest = old_traces[key]
                path = folder / manifest["arrays"]
                if hashlib.sha256(path.read_bytes()).hexdigest() != manifest["arrays_sha256"]:
                    raise ValueError("基线轨迹文件摘要不一致")
                old = result_from_dict(manifest["result"])
                if old.source_hash != baseline_release["source_hash"] or old.scenario != result.scenario:
                    raise ValueError("基线轨迹来源或人员表不一致")
                with np.load(path, allow_pickle=False) as arrays:
                    if set(arrays.files) != set(trace.arrays):
                        raise ValueError("轨迹字段不一致")
                    for field in arrays.files:
                        if not np.array_equal(arrays[field], trace.arrays[field], equal_nan=True):
                            raise ValueError(f"无事件、零反应时间基线发生变化 {filename} {field}")
                compare_result(manifest["result"], to_dict(result))
                matched.add(key)
                row["baseline_arrays_equal"] = True
            else:
                row["new_case"] = True
                if filename == "three-exit-closure.json":
                    if len(result.event_log) != 1 or result.event_log[0].status != "applied":
                        raise ValueError("三出口演示关闭事件未正常生效")
            references[f"runs/{name}.json"] = to_dict(result)
            rows.append(row)
    if matched != set(old_traces):
        raise ValueError("没有逐步复核全部原演示轨迹")
    with zipfile.ZipFile(baseline_root / "experiments/engine-hardening/raw-results.zip") as archive:
        for name in ("room-100", "corner-left-regression", "corner-right-regression"):
            old = loads(archive.read(f"runs/{name}.json").decode("utf-8"))
            reference = result_from_dict(old)
            start = time.monotonic()
            result = run_continuous_headless(reference.scenario, reference.config)
            compare_result(old, to_dict(result))
            references[f"runs/{name}.json"] = to_dict(result)
            rows.append({"case": name, "status": result.status, "population": len(result.scenario.agents),
                         "t100_s": result.metrics.t100_s, "physical_result_equal": True,
                         "wall_seconds": time.monotonic() - start, "logical_digest": result.logical_digest})
    if implementation_hash() != code_hash:
        raise ValueError("验证期间引擎源码发生变化")
    output.mkdir(parents=True, exist_ok=True)
    temporary = output / "raw-results.zip.tmp"
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, result in sorted(references.items()):
            archive.writestr(name, dumps(result))
    temporary.replace(output / "raw-results.zip")
    report = {"implementation_hash": code_hash, "baseline_source_hash": baseline_release["source_hash"],
              "program_version": "0.6.0-continuous", "model": "continuous-v3", "complete": True,
              "baseline_trajectory_pairs": len(matched), "new_trajectory_cases": len(rows) - len(matched) - 3,
              "cases": rows, "reference_count": len(references),
              "fast_cases": ["runs/three-exit-closure-B-v2.json", "runs/room-100.json"]}
    atomic_write(output / "verification.json", dumps(report))
    atomic_write(output / "evidence.json", dumps({"implementation_hash": code_hash,
                 "archive_sha256": hashlib.sha256((output / "raw-results.zip").read_bytes()).hexdigest(),
                 "fast_cases": report["fast_cases"], "reference_count": len(references)}))
    print(dumps(report), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "experiments/first-batch")
    args = parser.parse_args()
    verify(args.baseline_root, args.output)
