"""Frozen-engine, resumable comparison of online decisions with safe capacity assignment."""

import os
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
FROZEN_HASH = "3c6e679e145ba4af067870236f099ea6488c4b3b2069c05f9adcaa12369462a3"
SEEDS = (20000, 20007, 20014, 20021, 20028)
CONDITIONS = ("E1-two-exits", "E3-left", "E3-right", "E3-uniform", "E4-close", "E4-open",
              "E5-100", "E5-300", "E6-low-crowding")


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def execute(job):
    import sys
    sys.path.insert(0, str(Path(job["engine_root"]) / "src"))
    from safeflow.application.experiment import implementation_hash
    from safeflow.continuous import run_continuous_headless
    from safeflow.continuous.codec import result_from_dict
    from safeflow.continuous.engine import input_payload
    from safeflow.core.simulation import canonical_hash
    from safeflow.storage.codec import dumps, loads
    if implementation_hash() != FROZEN_HASH:
        raise ValueError("归因实验必须使用冻结的 v3 源码目录")
    reference = result_from_dict(job["reference"])
    config = replace(reference.config, exit_policy="capacity-safe")
    expected = canonical_hash(input_payload(reference.scenario, config))
    path = Path(job["output"])
    reused = path.exists()
    start = time.monotonic()
    if reused:
        result = result_from_dict(loads(path.read_text(encoding="utf-8")))
    else:
        result = run_continuous_headless(reference.scenario, config)
        write_json(path, json.loads(dumps(result)))
    if result.source_hash != FROZEN_HASH or result.input_hash != expected:
        raise ValueError("补充结果的输入或源码摘要不一致")
    if result.initial_targets != reference.initial_targets:
        raise ValueError("在线与静态对照的初始分配不一致")
    return {"condition_id": job["condition_id"], "seed": job["seed"], "reused": reused,
            "seconds": time.monotonic() - start, "static_status": result.status,
            "online_status": reference.status, "static_remaining": result.metrics.remaining_count,
            "initial_assignment_equal": True, "static_digest": result.logical_digest,
            "online_digest": reference.logical_digest, "static_input_hash": result.input_hash,
            "online_input_hash": reference.input_hash,
            **{key: getattr(result.metrics, key) for key in ("t95_s", "t100_s")},
            **{"online_" + key: getattr(reference.metrics, key) for key in ("t95_s", "t100_s")},
            "online_mean_switches": reference.metrics.mean_congestion_switches}


def analyze(rows):
    import numpy as np
    summary = []
    for condition in CONDITIONS:
        group = sorted((row for row in rows if row["condition_id"] == condition), key=lambda row: row["seed"])
        entry = {"condition_id": condition, "pairs": len(group),
                 "all_completed": all(row["static_status"] == row["online_status"] == "completed" for row in group)}
        for metric in ("t95_s", "t100_s"):
            values = [(row["online_" + metric] - row[metric]) / row[metric] for row in group
                      if row[metric] is not None and row["online_" + metric] is not None]
            entry[metric + "_valid_pairs"] = len(values)
            entry[metric + "_mean_relative"] = float(np.mean(values)) if values else None
            if values:
                sampled = np.random.default_rng(20261110).choice(values, (10000, len(values)), replace=True).mean(axis=1)
                entry[metric + "_ci95"] = list(map(float, np.quantile(sampled, (.025, .975))))
            else:
                entry[metric + "_ci95"] = None
        summary.append(entry)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine-root", type=Path, required=True)
    parser.add_argument("--archive", type=Path, default=ROOT / "experiments/engine-optimization/raw-results.zip")
    parser.add_argument("--output", type=Path, default=ROOT / "experiments/output/strategy-attribution-v3")
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    if not 1 <= args.workers <= 14:
        raise ValueError("进程数应在 1—14 之间")
    protocol = {"source_hash": FROZEN_HASH, "study": "retrospective H1 supplement, exploratory",
                "conditions": CONDITIONS, "seeds": SEEDS, "comparison": "frozen p09 versus capacity-safe",
                "changed_field": "config.exit_policy", "new_holdout": False, "bootstrap_seed": 20261110,
                "bootstrap_resamples": 10000, "planned_new_runs": len(CONDITIONS) * len(SEEDS),
                "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    protocol = json.loads(json.dumps(protocol))
    manifest = args.output / "protocol.json"
    if manifest.exists() and json.loads(manifest.read_text(encoding="utf-8")) != protocol:
        raise ValueError("补充实验协议已经冻结，请使用新目录")
    write_json(manifest, protocol)
    jobs = []
    with zipfile.ZipFile(args.archive) as archive:
        for condition in CONDITIONS:
            for seed in SEEDS:
                reference = json.loads(archive.read(f"research/holdout-h1/runs/{condition}-{seed}-p09.json"))
                jobs.append({"condition_id": condition, "seed": seed, "reference": reference,
                             "engine_root": str(args.engine_root.resolve()),
                             "output": str((args.output / "runs" / f"{condition}-{seed}-capacity-safe.json").resolve())})
    rows = []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(execute, job) for job in jobs]
        for future in as_completed(futures):
            rows.append(future.result())
            write_json(args.output / "progress.json", {"complete": len(rows) == len(jobs),
                       "completed": len(rows), "total": len(jobs), "rows": sorted(rows, key=lambda row: (row["condition_id"], row["seed"]))})
            print(json.dumps({"completed": len(rows), "total": len(jobs), **rows[-1]}, ensure_ascii=False), flush=True)
    write_json(args.output / "analysis.json", {"protocol": protocol, "summary": analyze(rows),
               "pairs": sorted(rows, key=lambda row: (row["condition_id"], row["seed"]))})


if __name__ == "__main__":
    main()
