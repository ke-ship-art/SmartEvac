"""Paired experiments, atomic checkpoints and transparent summary statistics."""

import csv
import hashlib
import io
import json
import os
import statistics
import uuid
from collections import defaultdict
from dataclasses import dataclass, replace
from contextlib import contextmanager
from pathlib import Path

from .calibration import calibrate_service_rate, config_for_strategy
from .scenarios import make_condition
from ..core.simulation import canonical_hash, run_headless
from ..storage.codec import dumps, loads, result_from_dict
from ..storage.models import RunResult, Scenario, SimulationConfig, StrategyParams


@dataclass(frozen=True, slots=True)
class FrozenExperimentInput:
    condition_id: str
    seed: int
    scenario: Scenario
    configs: tuple[SimulationConfig, ...]


@dataclass(frozen=True, slots=True)
class ExperimentRun:
    condition_id: str
    seed: int
    strategy: str
    result: RunResult


@dataclass(frozen=True, slots=True)
class ExperimentResult:
    runs: tuple[ExperimentRun, ...]
    cancelled: bool


def run_paired_experiment(frozen_inputs, strategies=("A", "B"), seed_list=None, cancel_token=None, on_result=None):
    """Run the supplied frozen cases. Configs include motion seeds and calibration."""
    runs = []
    seen = set()
    selected_seeds = None if seed_list is None else set(seed_list)
    for case in sorted(frozen_inputs, key=lambda item: (item.condition_id, item.seed)):
        if selected_seeds is not None and case.seed not in selected_seeds:
            continue
        configs = sorted(case.configs, key=lambda item: item.strategy)
        comparison_configs = [replace(c, strategy="A", strategy_params=StrategyParams()) for c in configs]
        if comparison_configs and any(c != comparison_configs[0] for c in comparison_configs[1:]):
            raise ValueError("配对实验只能改变策略及其参数，其他配置必须一致")
        for config in configs:
            if config.strategy not in strategies:
                continue
            key = (case.condition_id, case.seed, config.strategy)
            if key in seen:
                raise ValueError(f"重复实验键 {key}")
            seen.add(key)
            if config.motion_seed != case.seed:
                raise ValueError("配置运动种子必须等于冻结样本种子")
            if cancel_token is not None and cancel_token.is_set():
                return ExperimentResult(tuple(runs), True)
            result = run_headless(case.scenario, config, cancel_token)
            run = ExperimentRun(case.condition_id, case.seed, config.strategy, result)
            runs.append(run)
            if on_result is not None:
                on_result(run)
            if result.status == "cancelled":
                return ExperimentResult(tuple(runs), True)
    return ExperimentResult(tuple(runs), False)


def atomic_write(path, text):
    """Checkpoint one complete file, preserving an older file on write failure."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8", newline="") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def write_csv(path, rows, columns):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
    atomic_write(path, buffer.getvalue())


def summarize_runs(runs):
    grouped = defaultdict(list)
    paired = defaultdict(dict)
    raw_rows = []
    for run in runs:
        result = run.result
        row = {
            "condition_id": run.condition_id, "seed": run.seed, "strategy": run.strategy,
            "status": result.status, "remaining_count": result.metrics.remaining_count,
            "completion_rate": result.metrics.completion_rate,
            "t95_s": result.metrics.t95_s, "t100_s": result.metrics.t100_s,
            "mean_blocked_wait_s": result.metrics.mean_blocked_wait_s,
            "max_local_density_per_m2": result.metrics.max_local_density_per_m2,
            "mean_target_changes": result.metrics.mean_target_changes,
            "input_hash": result.input_hash, "logical_digest": result.logical_digest,
        }
        raw_rows.append(row)
        grouped[(run.condition_id, run.strategy)].append(run)
        paired[(run.condition_id, run.seed)][run.strategy] = run
    summary = []
    for (condition, strategy), group in sorted(grouped.items()):
        eligible = [r for r in group if r.result.status not in ("cancelled", "error")]
        row = {
            "condition_id": condition, "strategy": strategy, "sample_count": len(group),
            "eligible_count": len(eligible), "excluded_count": len(group) - len(eligible),
            "completed_count": sum(r.result.status == "completed" for r in eligible),
            "mean_completion_rate": statistics.mean(r.result.metrics.completion_rate for r in eligible) if eligible else None,
            "mean_remaining_count": statistics.mean(r.result.metrics.remaining_count for r in eligible) if eligible else None,
            "mean_target_changes": statistics.mean(r.result.metrics.mean_target_changes for r in eligible) if eligible else None,
        }
        for metric in ("t95_s", "t100_s"):
            values = [getattr(r.result.metrics, metric) for r in eligible if getattr(r.result.metrics, metric) is not None]
            row[f"{metric}_n"] = len(values)
            row[f"{metric}_mean"] = statistics.mean(values) if values else None
            row[f"{metric}_sd"] = statistics.stdev(values) if len(values) > 1 else None
        summary.append(row)
    differences = []
    for (condition, seed), group in sorted(paired.items()):
        row = {"condition_id": condition, "seed": seed}
        a, b = group.get("A"), group.get("B")
        for metric in ("t95_s", "t100_s"):
            complete = a is not None and b is not None and all(
                run.result.status not in ("cancelled", "error")
                and getattr(run.result.metrics, metric) is not None for run in (a, b)
            )
            row[f"{metric}_A_minus_B"] = getattr(a.result.metrics, metric) - getattr(b.result.metrics, metric) if complete else None
        event_eligible = a is not None and b is not None and all(
            run.result.status not in ("cancelled", "error") for run in (a, b)
        )
        row["same_actual_event_steps"] = bool(
            event_eligible and [(e.event_id, e.status, e.actual_step) for e in a.result.event_log]
            == [(e.event_id, e.status, e.actual_step) for e in b.result.event_log]
        )
        differences.append(row)
    return raw_rows, summary, differences


def _verify_cached(result, scenario, config):
    expected = canonical_hash({"scenario": scenario, "config": config})
    if result.input_hash != expected or result.program_version != "0.1.0":
        raise ValueError("已有原始结果的输入或程序版本不一致，请使用新的输出目录")
    if canonical_hash({"scenario": result.scenario, "config": result.config}) != expected:
        raise ValueError("已有原始结果中的输入副本损坏")


def implementation_hash():
    """Changes to executable source invalidate reuse of old checkpoints."""
    root = Path(__file__).resolve().parents[1]
    digest = hashlib.sha256()
    paths = [*root.rglob("*.py"), *root.glob("continuous/native/library.json")]
    for path in sorted(paths):
        digest.update(path.relative_to(root).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()


@contextmanager
def _output_lock(output):
    """OS-owned lock is released even if a process crashes."""
    with (output / ".lock").open("a+b") as stream:
        stream.seek(0, 2)
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            acquire = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            release = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            acquire = lambda: fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            release = lambda: fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        try:
            acquire()
        except OSError as error:
            raise RuntimeError("此输出目录正在被另一个实验进程使用") from error
        try:
            yield
        finally:
            stream.seek(0)
            release()


def run_matrix(matrix_path, output_dir, *, development=False, resume=False, cancel_token=None, progress=None):
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=resume)
    with _output_lock(output):
        return _run_matrix(matrix_path, output, development=development, resume=resume, cancel_token=cancel_token, progress=progress)


def _run_matrix(matrix_path, output_dir, *, development=False, resume=False, cancel_token=None, progress=None):
    matrix = loads(Path(matrix_path).read_text(encoding="utf-8-sig"))
    if matrix.get("schema_version") != "1.0":
        raise ValueError("仅支持实验矩阵版本 1.0")
    seeds = matrix["development_seeds" if development else "formal_seeds"]
    if set(matrix["development_seeds"]) & set(matrix["formal_seeds"]):
        raise ValueError("开发和正式种子必须互不重合")
    ids = [spec["condition_id"] for spec in matrix["conditions"]]
    if len(set(ids)) != len(ids) or len(set(seeds)) != len(seeds):
        raise ValueError("条件编号与种子不能重复")
    if any(not identifier or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for c in identifier) for identifier in ids):
        raise ValueError("条件编号只能使用字母、数字、连字符和下划线")
    output = Path(output_dir)
    code_hash = implementation_hash()
    identity = canonical_hash({"matrix": matrix, "development": development, "program_version": "0.1.0", "implementation_hash": code_hash})
    manifest_path = output / "manifest.json"
    if resume and manifest_path.exists():
        manifest = loads(manifest_path.read_text(encoding="utf-8-sig"))
        if manifest.get("experiment_hash") != identity:
            raise ValueError("实验矩阵与已有输出不一致，请指定新目录")
    elif resume and any(path.name != ".lock" for path in output.iterdir()):
        raise ValueError("已有输出缺少实验清单，不能安全续跑")
    manifest = {
        "schema_version": "1.0", "program_version": "0.1.0",
        "implementation_hash": code_hash, "experiment_hash": identity,
        "development": development, "seeds": seeds,
        "expected_runs": len(ids) * len(seeds) * 2, "matrix": matrix,
    }
    atomic_write(manifest_path, dumps(manifest))
    calibrations = {}
    for width in (1, 2):
        calibration = calibrate_service_rate(width, dt_s=matrix["dt_s"])
        calibrations[width] = calibration
        atomic_write(output / "calibrations" / f"width-{width}.json", dumps(calibration))
    runs = []
    cancelled = False
    for spec in matrix["conditions"]:
        for seed in seeds:
            if cancel_token is not None and cancel_token.is_set():
                cancelled = True
                break
            scenario = make_condition(spec, seed)
            atomic_write(output / "inputs" / f"{spec['condition_id']}-{seed}.json", dumps(scenario))
            configs = tuple(
                config_for_strategy(
                    scenario, strategy, seed, calibrations,
                    dt_s=matrix["dt_s"], max_steps=matrix["max_steps"],
                ) for strategy in ("A", "B")
            )
            needed = []
            for config in configs:
                path = output / "runs" / f"{spec['condition_id']}-{seed}-{config.strategy}.json"
                if path.exists():
                    cached = result_from_dict(loads(path.read_text(encoding="utf-8-sig")))
                    _verify_cached(cached, scenario, config)
                    if cached.status not in ("cancelled", "error"):
                        runs.append(ExperimentRun(spec["condition_id"], seed, config.strategy, cached))
                        continue
                needed.append(config)
            case = FrozenExperimentInput(spec["condition_id"], seed, scenario, tuple(needed))

            def save_run(run):
                path = output / "runs" / f"{run.condition_id}-{run.seed}-{run.strategy}.json"
                atomic_write(path, dumps(run.result))
                if progress is not None:
                    progress(run)

            pair = run_paired_experiment((case,), cancel_token=cancel_token, on_result=save_run)
            runs.extend(pair.runs)
            if pair.cancelled:
                cancelled = True
                break
        if cancelled:
            break
    raw_rows, summary, differences = summarize_runs(runs)
    for filename, rows in (("runs.csv", raw_rows), ("summary.csv", summary), ("paired_differences.csv", differences)):
        if rows:
            write_csv(output / filename, rows, list(rows[0]))
    paired_summary = []
    for condition_id in ids:
        for metric in ("t95_s", "t100_s"):
            values = [
                row[f"{metric}_A_minus_B"] for row in differences
                if row["condition_id"] == condition_id and row[f"{metric}_A_minus_B"] is not None
            ]
            paired_summary.append({
                "condition_id": condition_id, "metric": metric,
                "paired_count": len(values), "excluded_count": len(seeds) - len(values),
                "mean_A_minus_B": statistics.mean(values) if values else None,
                "sd_A_minus_B": statistics.stdev(values) if len(values) > 1 else None,
            })
    if paired_summary:
        write_csv(output / "paired_summary.csv", paired_summary, list(paired_summary[0]))
    error_count = sum(run.result.status == "error" for run in runs)
    manifest.update({
        "saved_runs": len(runs), "cancelled": cancelled, "error_runs": error_count,
        "complete": len(runs) == manifest["expected_runs"] and not cancelled and not error_count,
        "summary": summary,
    })
    atomic_write(manifest_path, dumps(manifest))
    return manifest
