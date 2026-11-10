"""Recheck every campaign result and package positive and negative evidence."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import csv
import hashlib
import math
from pathlib import Path
import shutil
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "experiments"))

from collect_continuous_evidence import verify_result
from engine_campaign import assess, read_calibration, recipe_hash
from safeflow.application.experiment import atomic_write, implementation_hash
from safeflow.core.simulation import canonical_hash
from safeflow.storage.codec import dumps, loads


def verified_summary(path):
    result = verify_result(Path(path))
    switches = sorted(agent.congestion_switches for agent in result.agent_summaries)
    if len(switches) != result.metrics.initial_count:
        raise ValueError("统计记录缺少个人摘要")
    if sum(switches) / len(switches) != result.metrics.mean_congestion_switches:
        raise ValueError("个人记录与平均改道数不一致")
    return {"source_hash": result.source_hash, "scene_hash": canonical_hash(result.scenario),
            "policy": result.config.exit_policy, "switch_total": sum(switches),
            "p95_switches": switches[math.ceil(.95 * len(switches)) - 1],
            "values": {"status": result.status, "remaining": result.metrics.remaining_count,
                       "t95_s": result.metrics.t95_s, "t100_s": result.metrics.t100_s,
                       "logical_digest": result.logical_digest, "input_hash": result.input_hash,
                       "mean_switches": result.metrics.mean_congestion_switches}}


def collect(source, target, workers=4):
    with ProcessPoolExecutor(max_workers=workers) as pool:
        return _collect(source, target, pool)


def verify_research_decision(source, identity, stage_rows, stage_manifests, decision):
    if "scan" not in stage_rows:
        return False
    variants = stage_manifests["scan"]["variants"]
    assessed = [assess(stage_rows["scan"], name) for name, _, _ in variants if name != "A"]
    saved = loads((source / "parameter-selection.json").read_text(encoding="utf-8"))
    if assessed != saved:
        raise ValueError("参数筛选与原始配对结果不一致")
    acceptable = sorted((item for item in assessed if item["passed"]),
                        key=lambda item: sum(row["t100_s_mean_relative"] for row in item["conditions"]))
    expected = {"recommended": "nearest", "candidate_passed": False,
                "reason": "no candidate passed development gates; holdout unopened"}
    if acceptable:
        if "review" not in stage_rows:
            raise ValueError("最终决策缺少开发复核阶段")
        reviewed = [assess(stage_rows["review"], item["variant"]) for item in acceptable[:2]]
        saved = loads((source / "development-review.json").read_text(encoding="utf-8"))
        if reviewed != saved:
            raise ValueError("开发复核与原始配对结果不一致")
        passed = [item for item in reviewed if item["passed"]]
        expected["reason"] = "development review failed; holdout unopened"
        if passed:
            chosen = passed[0]["variant"]
            params = next(values for name, _, values in variants if name == chosen)
            frozen = {"source_hash": identity["source_hash"], "recipe_hash": identity["recipe_hash"],
                      "variant": chosen, "params": params, "policy": "B-v2"}
            saved = loads((source / "candidate-frozen.json").read_text(encoding="utf-8"))
            if saved != frozen or "holdout-h1" not in stage_rows:
                raise ValueError("独立验证缺少一致的冻结候选或运行结果")
            acceptance = assess(stage_rows["holdout-h1"], chosen, bootstrap=True)
            expected = {"recommended": "B-v2" if acceptance["passed"] else "nearest",
                        "candidate_passed": acceptance["passed"], "frozen_candidate": frozen}
        elif (source / "candidate-frozen.json").exists() or "holdout-h1" in stage_rows:
            raise ValueError("开发复核失败后仍出现独立验证结果")
    if decision != expected:
        raise ValueError("交付推荐与冻结门槛复算不一致")
    return True


def _collect(source, target, pool):
    source, target = Path(source).resolve(), Path(target).resolve()
    if target.is_relative_to(source):
        raise ValueError("归档目录须位于原始运行目录之外")
    identity = loads((source / "identity.json").read_text(encoding="utf-8"))
    if identity["source_hash"] != implementation_hash():
        raise ValueError("源代码与研究记录不一致")
    if identity.get("recipe_hash") != recipe_hash():
        raise ValueError("实验脚本与研究记录不一致")
    launcher_hash = hashlib.sha256((ROOT / "experiments/run_engine_campaign.py").read_bytes()).hexdigest()
    for path in source.glob("runtime-launcher-*.json"):
        audit = loads(path.read_text(encoding="utf-8"))
        if (audit["launcher_sha256"] != launcher_hash or audit["source_hash"] != identity["source_hash"]
                or audit["recipe_hash"] != identity["recipe_hash"]):
            raise ValueError("文件写入重试启动器与研究记录不一致")
    decision = loads((source / "delivery-decision.json").read_text(encoding="utf-8"))
    for directory, helper in (("development-precompute", "precompute_development.py"),
                              ("review-precompute", "precompute_review.py")):
        auxiliary = source / directory / "identity.json"
        if auxiliary.exists():
            auxiliary_identity = loads(auxiliary.read_text(encoding="utf-8"))
            helper_hash = hashlib.sha256((ROOT / "experiments" / helper).read_bytes()).hexdigest()
            if auxiliary_identity["auxiliary_source_sha256"] != helper_hash:
                raise ValueError("辅助预计算脚本与运行记录不一致")
    measured = read_calibration(source / "calibrations/width-1.0.json")
    count = sum(measured.warmup_s < record.time_s <= measured.measurement_end_s for record in measured.result.exit_events)
    if (measured.result.source_hash != identity["source_hash"] or count != measured.departures
            or measured.rate.rate_per_s != count / (measured.measurement_end_s - measured.warmup_s)):
        raise ValueError("服务率与独立队列原始记录不一致")
    stages = []
    stage_rows = {}
    stage_manifests = {}
    rejected_reasons = Counter()
    for name in ("smoke", "mechanisms", "scan", "review", "holdout-h1",
                 "development-precompute/baselines-d2", "review-precompute/candidates-d2"):
        folder = source / name
        manifest_path = folder / "manifest.json"
        if not manifest_path.exists():
            continue
        manifest = loads(manifest_path.read_text(encoding="utf-8"))
        with (folder / "runs.csv").open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        if not manifest["complete"] or len(rows) != manifest["run_count"]:
            raise ValueError(f"阶段缺少结果 {name}")
        expected_keys = {(case["condition_id"], seed, variant[0]) for case in manifest["cases"]
                         for seed in manifest["seeds"] for variant in manifest["variants"]}
        actual_keys = {(row["condition_id"], int(row["seed"]), row["variant"]) for row in rows}
        if expected_keys != actual_keys or len(actual_keys) != len(rows):
            raise ValueError("运行矩阵出现缺失或重复样本")
        scenes = {}
        statuses = Counter()
        reused = 0
        assessment_rows = []
        result_paths = [(folder / "runs" / f"{row['condition_id']}-{row['seed']}-{row['variant']}.json").resolve() for row in rows]
        if any(not path.is_relative_to(source) for path in result_paths):
            raise ValueError("结果路径超出研究目录")
        summaries = pool.map(verified_summary, result_paths, chunksize=4)
        for row, path, summary in zip(rows, result_paths, summaries):
            if summary["source_hash"] != identity["source_hash"]:
                raise ValueError("结果源代码摘要不一致")
            values = summary["values"]
            if any(row[key] != ("" if value is None else str(value)) for key, value in values.items()):
                raise ValueError(f"汇总字段不一致 {path}")
            if float(row["p95_switches"]) != summary["p95_switches"]:
                raise ValueError("个人记录与改道次数第 95 百分位不一致")
            scene_hash = summary["scene_hash"]
            key = row["condition_id"], row["seed"]
            if key in scenes and scenes[key] != scene_hash:
                raise ValueError("配对实验没有共用同一份冻结人员表")
            scenes[key] = scene_hash
            statuses[values["status"]] += 1
            reused += bool(row["reused_from"])
            typed = dict(row, seed=int(row["seed"]))
            for field in ("t95_s", "t100_s", "mean_switches", "p95_switches"):
                typed[field] = float(row[field]) if row[field] else None
            assessment_rows.append(typed)
            if name == "holdout-h1" and summary["policy"] == "B-v2":
                log = path.with_suffix(".diagnostics") / "switch_events.csv"
                with log.open(encoding="utf-8", newline="") as stream:
                    evaluations = list(csv.DictReader(stream))
                accepted = sum(entry["accepted"] == "True" for entry in evaluations)
                if accepted != summary["switch_total"]:
                    raise ValueError("H1 决策日志与人员主动改道数不一致")
                rejected_reasons.update(entry["reason"] for entry in evaluations if entry["accepted"] == "False")
        if name == "holdout-h1":
            recomputed = assess(assessment_rows, decision["frozen_candidate"]["variant"], bootstrap=True)
            saved = loads((source / "acceptance-result.json").read_text(encoding="utf-8"))
            if recomputed != saved:
                raise ValueError("H1 逐对复算与原验收结论不一致")
        stage_rows[name] = assessment_rows
        stage_manifests[name] = manifest
        stages.append({"stage": name, "run_count": len(rows), "computed_runs": len(rows) - reused,
                       "reused_runs": reused, "statuses": dict(statuses),
                       "auxiliary": "-precompute/" in name})
    decision_verified = verify_research_decision(source, identity, stage_rows, stage_manifests, decision)
    attempts = []
    attempt_paths = [path for path in source.rglob("attempts/*.json") if not path.name.endswith(".meta.json")]
    for path, summary in zip(attempt_paths, pool.map(verified_summary, attempt_paths, chunksize=4)):
        if summary["source_hash"] != identity["source_hash"]:
            raise ValueError("保留的运行尝试源代码摘要不一致")
        attempts.append({"path": path.relative_to(source).as_posix(), "status": summary["values"]["status"],
                         "logical_digest": summary["values"]["logical_digest"]})
    target.mkdir(parents=True, exist_ok=True)
    archive = target / "raw-results.zip"
    temporary = archive.with_suffix(".zip.tmp")
    paths = [path for path in source.rglob("*") if path.is_file()
             and path.name not in (".lock", "progress.json", "CANCEL")
             and "result-cache" not in path.relative_to(source).parts]
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as stream:
            for path in sorted(paths):
                stream.write(path, f"research/{path.relative_to(source).as_posix()}")
            for path in sorted((ROOT / "src").rglob("*.py")):
                stream.write(path, f"source/{path.relative_to(ROOT).as_posix()}")
            for name in ("engine_campaign.py", "grid_mechanisms.py", "collect_engine_campaign.py",
                         "precompute_development.py", "precompute_review.py", "run_engine_campaign.py",
                         "analyze_engine_campaign.py", "matrix.json"):
                stream.write(ROOT / "experiments" / name, f"source/experiments/{name}")
        if implementation_hash() != identity["source_hash"] or recipe_hash() != identity["recipe_hash"]:
            raise ValueError("收集期间源代码或实验设计发生变化")
        temporary.replace(archive)
    finally:
        temporary.unlink(missing_ok=True)
    for name in ("identity.json", "parameter-selection.json", "development-review.json", "candidate-frozen.json",
                 "acceptance-result.json", "delivery-decision.json"):
        path = source / name
        if path.exists():
            shutil.copy2(path, target / name)
    for stage in stages:
        for name in ("runs.csv", "paired_differences.csv", "manifest.json"):
            path = source / stage["stage"] / name
            if path.exists():
                destination = target / stage["stage"] / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                if name == "runs.csv":
                    with path.open(encoding="utf-8", newline="") as stream:
                        reader = csv.DictReader(stream)
                        columns = reader.fieldnames
                        public_rows = list(reader)
                    for row in public_rows:
                        row["path"] = f"research/{stage['stage']}/runs/{row['condition_id']}-{row['seed']}-{row['variant']}.json"
                    with destination.open("w", encoding="utf-8", newline="") as stream:
                        writer = csv.DictWriter(stream, fieldnames=columns)
                        writer.writeheader()
                        writer.writerows(public_rows)
                else:
                    shutil.copy2(path, destination)
    evidence = {"source_hash": identity["source_hash"], "recipe_hash": identity["recipe_hash"],
                "all_result_hashes_verified": True, "metrics_recomputed_from_departures": True,
                "paired_populations_verified": True, "stages": stages, "decision": decision,
                "development_selection_and_final_decision_verified": decision_verified,
                "retained_attempts": attempts, "h1_rejected_decision_reasons": dict(rejected_reasons),
                "archive": archive.name, "archive_bytes": archive.stat().st_size,
                "archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest()}
    atomic_write(target / "evidence.json", dumps(evidence))
    print(dumps(evidence))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("input_dir")
    parser.add_argument("--output", default=str(ROOT / "experiments/engine-optimization"))
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    collect(args.input_dir, args.output, args.workers)
