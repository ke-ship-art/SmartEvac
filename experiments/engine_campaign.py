"""Resumable continuous-engine development and sealed holdout evaluation."""

import os
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")

import argparse
import hashlib
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import replace
import itertools
import json
import math
from pathlib import Path
import shutil
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "experiments"))

import numpy as np

from safeflow.application.experiment import atomic_write, implementation_hash, write_csv, _output_lock
from safeflow.application.scenarios import make_condition
from safeflow.continuous import ContinuousConfig, StrategyParams, from_grid_scenario, run_continuous_headless
from safeflow.continuous.calibration import Calibration, calibrate, rates_for
from safeflow.continuous.codec import result_from_dict, scenario_from_dict
from safeflow.continuous.diagnostics import Diagnostics
from safeflow.continuous.engine import input_payload, logical_digest
from safeflow.continuous.models import ServiceRate
from safeflow.core.simulation import canonical_hash
from safeflow.storage.codec import decode, dumps, loads


class CancelFile:
    def __init__(self, path):
        self.path = Path(path)

    def is_set(self):
        return self.path.exists()


class DecisionLog(Diagnostics):
    """Keep every accepted/rejected evaluation without regional sampling."""

    def sample(self, engine, phase="step_end"):
        pass


def conditions():
    matrix = loads((ROOT / "experiments/matrix.json").read_text(encoding="utf-8"))
    return [dict(case, horizon_s=600.0 if case["layout"] == "bottleneck" or case["condition_id"] == "E1-one-exit" else 240.0)
            for case in matrix["conditions"] if case["condition_id"] != "E5-200"]


def recipe_hash():
    digest = hashlib.sha256()
    for name in ("experiments/engine_campaign.py", "experiments/grid_mechanisms.py", "experiments/matrix.json"):
        digest.update(name.encode("utf-8"))
        digest.update((ROOT / name).read_bytes())
    return digest.hexdigest()


def calibration_file(output, source_hash):
    path = output / "calibrations/width-1.0.json"
    if path.exists():
        data = loads(path.read_text(encoding="utf-8"))
        if data["implementation_hash"] != source_hash:
            raise ValueError("标定源代码发生变化，请使用新的研究目录")
        return path
    measured = calibrate(1.0)
    atomic_write(path, dumps({"implementation_hash": source_hash, "measurement": measured}))
    return path


def read_calibration(path):
    data = loads(Path(path).read_text(encoding="utf-8"))["measurement"]
    return Calibration(decode(data["rate"], ServiceRate), data["warmup_s"], data["measurement_end_s"],
                       data["departures"], result_from_dict(data["result"]))


def job_config(scene, policy, values, measured, horizon):
    config = ContinuousConfig(exit_policy=policy, max_steps=round(horizon / .02))
    if policy != "nearest":
        params = replace(StrategyParams(service_rates=rates_for(scene, [measured])), **values)
        config = replace(config, strategy_params=params)
    return config


def result_row(job, result, seconds, reused=None):
    switches = sorted(agent.congestion_switches for agent in result.agent_summaries)
    return {
        "condition_id": job["case"]["condition_id"], "seed": job["seed"],
        "variant": job["variant"], "policy": result.config.exit_policy,
        "status": result.status, "remaining": result.metrics.remaining_count,
        "t95_s": result.metrics.t95_s, "t100_s": result.metrics.t100_s,
        "mean_switches": result.metrics.mean_congestion_switches,
        "p95_switches": switches[math.ceil(.95 * len(switches)) - 1],
        "wall_seconds": seconds, "logical_digest": result.logical_digest,
        "input_hash": result.input_hash, "source_hash": result.source_hash,
        "reused_from": reused, "path": job["result_path"],
    }


def execute(job):
    source_hash = implementation_hash()
    if source_hash != job["source_hash"] or recipe_hash() != job["recipe_hash"]:
        raise ValueError("运行期间源代码或实验脚本变化")
    scene = scenario_from_dict(loads(Path(job["input_path"]).read_text(encoding="utf-8")))
    measured = read_calibration(job["calibration"])
    config = job_config(scene, job["policy"], job["values"], measured, job["case"]["horizon_s"])
    path = Path(job["result_path"])
    metadata = path.with_suffix(".meta.json")
    needs_log = job.get("diagnostics") or job.get("decisions_only")
    if path.exists() and metadata.exists():
        result = result_from_dict(loads(path.read_text(encoding="utf-8")))
        if result.source_hash != source_hash or result.input_hash != canonical_hash(input_payload(scene, config)):
            raise ValueError("已有运行配置或源代码不一致")
        if result.status != "cancelled":
            if needs_log and not (path.with_suffix(".diagnostics") / "switch_events.csv").exists():
                raise ValueError("已有结果缺少必需的决策日志，请恢复完整运行目录")
            return loads(metadata.read_text(encoding="utf-8"))
        attempt = path.parent / "attempts" / f"{path.stem}-{result.run_id}.json"
        atomic_write(attempt, dumps(result))
        previous_row = loads(metadata.read_text(encoding="utf-8"))
        previous_row["path"] = str(attempt)
        atomic_write(attempt.with_suffix(".meta.json"), dumps(previous_row))
        previous_diagnostics = path.with_suffix(".diagnostics")
        if previous_diagnostics.exists():
            shutil.copytree(previous_diagnostics, attempt.with_suffix(".diagnostics"), dirs_exist_ok=True)
    expected_hash = canonical_hash(input_payload(scene, config))
    cache = Path(job["cache_dir"]) / f"{expected_hash}.json"
    if cache.exists() and not needs_log:
        result = result_from_dict(loads(cache.read_text(encoding="utf-8")))
        if result.source_hash != source_hash or result.input_hash != expected_hash:
            raise ValueError("复用结果与代码或配置不一致")
        if result.status != "cancelled":
            atomic_write(path, dumps(result))
            row = result_row(job, result, 0.0, result.logical_digest)
            atomic_write(metadata, dumps(row))
            return row
    start = time.perf_counter()
    diagnostics = None
    if job.get("diagnostics"):
        diagnostics = Diagnostics()
    elif job.get("decisions_only"):
        diagnostics = DecisionLog()
    result = run_continuous_headless(scene, config, CancelFile(job["cancel_path"]), diagnostics=diagnostics)
    if implementation_hash() != source_hash or recipe_hash() != job["recipe_hash"]:
        raise ValueError("源代码或实验脚本在运行期间发生变化")
    atomic_write(path, dumps(result))
    if result.status != "cancelled":
        atomic_write(cache, dumps(result))
    if diagnostics is not None:
        diagnostics.write(path.with_suffix(".diagnostics"), result)
    row = result_row(job, result, time.perf_counter() - start)
    atomic_write(metadata, dumps(row))
    return row


def equivalent_single_exit(job, baseline):
    scene = baseline.scenario
    if len(scene.exits) != 1:
        raise ValueError("等价复用仅用于单出口场景")
    measured = read_calibration(job["calibration"])
    config = job_config(scene, job["policy"], job["values"], measured, job["case"]["horizon_s"])
    run_id = uuid.uuid4().hex
    result = replace(baseline, config=config, run_id=run_id,
                     input_hash=canonical_hash(input_payload(scene, config)), logical_digest="",
                     final_snapshot=replace(baseline.final_snapshot, run_id=run_id))
    result = replace(result, logical_digest=logical_digest(result))
    # Same sole target, no voluntary switch, identical movement. Record reuse.
    result_from_dict(loads(dumps(result)))
    atomic_write(job["result_path"], dumps(result))
    if job.get("decisions_only"):
        DecisionLog().write(Path(job["result_path"]).with_suffix(".diagnostics"), result)
    row = result_row(job, result, 0.0, baseline.logical_digest)
    atomic_write(Path(job["result_path"]).with_suffix(".meta.json"), dumps(row))
    return row


def run_stage(output, name, cases, seeds, variants, measured_path, source_hash, workers):
    identity = loads((output / "identity.json").read_text(encoding="utf-8"))
    expected_recipe = identity["recipe_hash"]
    if recipe_hash() != expected_recipe:
        raise ValueError("实验脚本与冻结设计不一致")
    stage = output / name
    stage.mkdir(parents=True, exist_ok=True)
    jobs = []
    for case, seed in itertools.product(cases, seeds):
        scene = from_grid_scenario(make_condition(case, seed))
        input_path = stage / "inputs" / f"{case['condition_id']}-{seed}.json"
        atomic_write(input_path, dumps(scene))
        for variant, policy, values in variants:
            jobs.append({"case": case, "seed": seed, "variant": variant, "policy": policy, "values": values,
                         "input_path": str(input_path), "calibration": str(measured_path), "source_hash": source_hash,
                         "cancel_path": str(output / "CANCEL"),
                         "cache_dir": str(output / "result-cache"),
                         "recipe_hash": expected_recipe,
                         "diagnostics": name == "mechanisms" and seed == seeds[0],
                         "decisions_only": name == "holdout-h1" and policy == "B-v2",
                         "result_path": str(stage / "runs" / f"{case['condition_id']}-{seed}-{variant}.json")})
    single = {case["condition_id"] for case in cases
              if len(make_condition(case, seeds[0]).exits) == 1}
    deferred = [job for job in jobs if job["case"]["condition_id"] in single and job["variant"] != "A"]
    regular = [job for job in jobs if job not in deferred]
    rows = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(execute, job): job for job in regular}
        try:
            for future in as_completed(futures):
                row = future.result()
                rows.append(row)
                atomic_write(output / "progress.json", dumps({"stage": name, "done": len(rows), "total": len(jobs), "last": row}))
                print(f"{name} {len(rows)}/{len(jobs)} {row['condition_id']} {row['variant']} {row['status']}", flush=True)
                if row["status"] == "cancelled":
                    raise KeyboardInterrupt
        except KeyboardInterrupt:
            (output / "CANCEL").touch()
            for future in futures:
                future.cancel()
            raise
    for job in deferred:
        baseline_path = stage / "runs" / f"{job['case']['condition_id']}-{job['seed']}-A.json"
        baseline = result_from_dict(loads(baseline_path.read_text(encoding="utf-8")))
        rows.append(equivalent_single_exit(job, baseline))
    rows.sort(key=lambda row: (row["condition_id"], row["seed"], row["variant"]))
    if recipe_hash() != expected_recipe:
        raise ValueError("实验脚本在运行期间发生变化")
    write_csv(stage / "runs.csv", rows, list(rows[0]))
    baselines = {(row["condition_id"], row["seed"]): row for row in rows if row["variant"] == "A"}
    pairs = []
    for row in rows:
        if row["variant"] == "A":
            continue
        baseline = baselines[row["condition_id"], row["seed"]]
        pair = {key: row[key] for key in ("condition_id", "seed", "variant", "status", "remaining")}
        pair["baseline_status"] = baseline["status"]
        for metric in ("t95_s", "t100_s"):
            valid = row[metric] is not None and baseline[metric] is not None
            pair[f"{metric}_difference"] = row[metric] - baseline[metric] if valid else None
            pair[f"{metric}_relative"] = row[metric] / baseline[metric] - 1 if valid else None
        pairs.append(pair)
    if pairs:
        write_csv(stage / "paired_differences.csv", pairs, list(pairs[0]))
    atomic_write(stage / "manifest.json", dumps({"source_hash": source_hash, "cases": cases, "seeds": seeds,
                                               "variants": variants, "run_count": len(rows), "complete": True,
                                               "single_exit_equivalent_reuse": len(deferred)}))
    return rows


def assess(rows, variant, bootstrap=False):
    baseline = {(row["condition_id"], row["seed"]): row for row in rows if row["variant"] == "A"}
    grouped = {}
    for row in rows:
        if row["variant"] == variant:
            grouped.setdefault(row["condition_id"], []).append(row)
    results = []
    for condition, group in sorted(grouped.items()):
        completed = all(row["status"] == "completed" and baseline[(condition, row["seed"])]["status"] == "completed" for row in group)
        entry = {"condition_id": condition, "sample_count": len(group), "completed_pairs": completed,
                 "mean_switches_max": max(row["mean_switches"] for row in group),
                 "p95_switches_max": max(row["p95_switches"] for row in group)}
        for metric in ("t95_s", "t100_s"):
            values = [(row[metric] - baseline[(condition, row["seed"])][metric]) / baseline[(condition, row["seed"])][metric]
                      for row in group if row[metric] is not None and baseline[(condition, row["seed"])][metric] is not None]
            entry[f"{metric}_valid_n"] = len(values)
            entry[f"{metric}_mean_relative"] = float(np.mean(values)) if values else None
            entry[f"{metric}_max_relative"] = max(values) if values else None
            if bootstrap and values:
                rng = np.random.default_rng(20261108)
                sampled = rng.choice(values, (10000, len(values)), replace=True).mean(axis=1)
                entry[f"{metric}_ci95"] = list(map(float, np.quantile(sampled, (.025, .975))))
        noninferior = completed and all(entry[f"{metric}_mean_relative"] <= .05 and entry[f"{metric}_max_relative"] <= .20
                                         for metric in ("t95_s", "t100_s"))
        if bootstrap and noninferior:
            noninferior = all(entry[f"{metric}_ci95"][1] <= .05 for metric in ("t95_s", "t100_s"))
        stable = entry["mean_switches_max"] <= 2 and entry["p95_switches_max"] <= 4
        benefit = True
        if condition in ("E3-left", "E3-right"):
            benefit = completed and entry["t100_s_mean_relative"] <= -.05
            if bootstrap and benefit:
                benefit = entry["t100_s_ci95"][1] < 0
        entry["passed"] = bool(noninferior and stable and benefit)
        results.append(entry)
    return {"variant": variant, "passed": bool(results) and all(row["passed"] for row in results), "conditions": results}


def run_grid_diagnosis(output):
    from grid_mechanisms import run
    from safeflow.application.calibration import calibrate_service_rate, config_for_strategy
    from safeflow.core.simulation import run_headless
    measured = {2: calibrate_service_rate(2)}
    selected = [case for case in conditions() if case["condition_id"] in ("E3-left", "E3-right", "E3-uniform", "E6-low-crowding")]
    rows = []
    for case, seed in itertools.product(selected, range(10010, 10015)):
        scene = make_condition(case, seed)
        config = config_for_strategy(scene, "B", seed, measured)
        baseline = run_headless(scene, config)
        for mechanism in ("A", "C0", "C1", "C1-natural", "C2", "C3", "capacity"):
            result = run_headless(scene, config_for_strategy(scene, "A", seed, measured)) if mechanism == "A" else run(scene, config, mechanism)
            if mechanism == "C0" and result.logical_digest != baseline.logical_digest:
                raise ValueError("C0 未精确复现历史 B-v1")
            path = output / "grid-diagnosis" / f"{case['condition_id']}-{seed}-{mechanism}.json"
            atomic_write(path, dumps({"protocol": "grid-mechanism-research-v1", "mechanism": mechanism,
                                      "source_hash": implementation_hash(), "result": result}))
            waves = {}
            for change in result.target_changes:
                if change.reason == "congestion":
                    waves[change.step_index] = waves.get(change.step_index, 0) + 1
            rows.append({"condition_id": case["condition_id"], "seed": seed, "mechanism": mechanism,
                         "status": result.status, "t100_s": result.metrics.t100_s,
                         "mean_switches": result.metrics.mean_target_changes,
                         "first_switch_step": min(waves) if waves else None,
                         "largest_batch": max(waves.values()) if waves else 0,
                         "C0_matches": mechanism != "C0" or result.logical_digest == baseline.logical_digest})
    write_csv(output / "grid-diagnosis/summary.csv", rows, list(rows[0]))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default=str(ROOT / "experiments/output/engine-optimization"))
    parser.add_argument("--stage", choices=("smoke", "mechanisms", "all"), default="all")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    if args.resume:
        (output / "CANCEL").unlink(missing_ok=True)
    if (output / "CANCEL").exists():
        raise ValueError("存在取消标记，恢复时请加 --resume")
    with _output_lock(output):
        code_hash = implementation_hash()
        identity_path = output / "identity.json"
        identity = {"source_hash": code_hash, "conditions": conditions(), "holdout_seeds": list(range(20000, 20030)),
                    "recipe_hash": recipe_hash(), "baseline_aliases": {"E5-200": "E3-uniform"},
                    "development_budget": "one mechanism family, 12 combinations; native D1 uses three seeds; H1 unchanged",
                    "budget_reason": "measured Windows wall time; freeze fraction at 0.1 and scan beta/interval/cooldown before H1",
                    "holdout_policy": "frozen candidate only, no retuning", "workers": args.workers}
        if identity_path.exists():
            previous = loads(identity_path.read_text(encoding="utf-8"))
            if any(previous[key] != identity[key] for key in ("source_hash", "conditions", "holdout_seeds", "holdout_policy")):
                raise ValueError("研究目录对应不同源代码或实验设计，请使用新目录")
            if "recipe_hash" in previous and previous["recipe_hash"] != identity["recipe_hash"]:
                raise ValueError("实验脚本发生变化，请使用新的研究目录")
        atomic_write(identity_path, dumps(identity))
        measured = calibration_file(output, code_hash)
        focus = [case for case in conditions() if case["condition_id"] in ("E3-left", "E3-right", "E3-uniform", "E6-low-crowding")]
        if args.stage == "smoke":
            run_stage(output, "smoke", focus, [10010], [("A", "nearest", {}), ("B1", "B-v1", {}), ("B2", "B-v2", {})], measured, code_hash, args.workers)
            return
        run_grid_diagnosis(output)
        variants = [("A", "nearest", {}), ("B1", "B-v1", {})]
        variants += [(policy, policy, {}) for policy in ("C1", "C1-natural", "C2", "C3", "capacity", "capacity-safe", "B-v2")]
        mechanisms = run_stage(output, "mechanisms", focus, [10010, 10011, 10012], variants, measured, code_hash, args.workers)
        if args.stage == "mechanisms":
            return
        grid = [dict(zip(("beta", "evaluation_interval_s", "cooldown_s", "min_improvement_fraction"), values))
                for values in itertools.product((.25, .5, 1.), (1., 2.), (2., 5.), (.1,))]
        variants = [("A", "nearest", {})] + [(f"p{i:02d}", "B-v2", values) for i, values in enumerate(grid)]
        scan = run_stage(output, "scan", focus, list(range(10020, 10025)), variants, measured, code_hash, args.workers)
        assessments = [assess(scan, f"p{i:02d}") for i in range(len(grid))]
        atomic_write(output / "parameter-selection.json", dumps(assessments))
        acceptable = [item for item in assessments if item["passed"]]
        acceptable.sort(key=lambda item: sum(row["t100_s_mean_relative"] for row in item["conditions"]))
        if not acceptable:
            atomic_write(output / "delivery-decision.json", dumps({"recommended": "nearest", "candidate_passed": False,
                                                                  "reason": "no candidate passed development gates; holdout unopened"}))
            return
        finalists = acceptable[:2]
        variants = [("A", "nearest", {}), ("B1", "B-v1", {})] + [(item["variant"], "B-v2", grid[int(item["variant"][1:])]) for item in finalists]
        review = run_stage(output, "review", conditions(), list(range(10020, 10030)), variants, measured, code_hash, args.workers)
        passed = [assess(review, item["variant"]) for item in finalists]
        atomic_write(output / "development-review.json", dumps(passed))
        passed = [item for item in passed if item["passed"]]
        if not passed:
            atomic_write(output / "delivery-decision.json", dumps({"recommended": "nearest", "candidate_passed": False,
                                                                  "reason": "development review failed; holdout unopened"}))
            return
        chosen = passed[0]["variant"]
        frozen = {"source_hash": code_hash, "recipe_hash": recipe_hash(), "variant": chosen,
                  "params": grid[int(chosen[1:])], "policy": "B-v2"}
        frozen_path = output / "candidate-frozen.json"
        if frozen_path.exists() and loads(frozen_path.read_text(encoding="utf-8")) != frozen:
            raise ValueError("已冻结的候选不能在原 H1 目录中替换")
        atomic_write(frozen_path, dumps(frozen))
        holdout = run_stage(output, "holdout-h1", conditions(), list(range(20000, 20030)),
                            [("A", "nearest", {}), ("B1", "B-v1", {}), (chosen, "B-v2", frozen["params"])],
                            measured, code_hash, args.workers)
        acceptance = assess(holdout, chosen, bootstrap=True)
        atomic_write(output / "acceptance-result.json", dumps(acceptance))
        atomic_write(output / "delivery-decision.json", dumps({"recommended": "B-v2" if acceptance["passed"] else "nearest",
                                                               "candidate_passed": acceptance["passed"], "frozen_candidate": frozen}))


if __name__ == "__main__":
    main()
