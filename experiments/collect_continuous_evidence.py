"""Verify and archive continuous-model results, including incomplete samples."""

import argparse
import hashlib
import math
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from safeflow.application.experiment import atomic_write, implementation_hash
from safeflow.continuous.codec import result_from_dict
from safeflow.storage.codec import dumps, loads


def verify_result(path):
    result = result_from_dict(loads(path.read_text(encoding="utf-8")))
    metrics = result.metrics
    times = sorted(record.time_s for record in result.exit_events)
    threshold = math.ceil(0.95 * metrics.initial_count)
    t95 = times[threshold - 1] if len(times) >= threshold else None
    t100 = times[-1] if len(times) == metrics.initial_count else None
    if (metrics.t95_s, metrics.t100_s) != (t95, t100):
        raise ValueError(f"离场记录与时间指标不一致 {path.name}")
    if metrics.evacuated_count != len(times) or metrics.completion_rate != len(times) / metrics.initial_count:
        raise ValueError(f"离场记录与完成率不一致 {path.name}")
    if len({record.agent_id for record in result.exit_events}) != len(times):
        raise ValueError(f"离场人员重复 {path.name}")
    if not result.series or result.series[-1].evacuated_count != len(times):
        raise ValueError(f"最终曲线计数不一致 {path.name}")
    for before, after in zip(result.series, result.series[1:]):
        if after.evacuated_count < before.evacuated_count or after.evacuated_count + after.remaining_count != metrics.initial_count:
            raise ValueError(f"曲线人数不守恒或累计计数回退 {path.name}")
    return result


def collect(input_dir, output_dir):
    source, target = Path(input_dir), Path(output_dir)
    report_path = source / "verification.json"
    report = loads(report_path.read_text(encoding="utf-8"))
    code_hash = implementation_hash()
    if report["implementation_hash"] != code_hash:
        raise ValueError("当前源代码与验证记录不一致，请使用对应的源代码快照")
    paths = [report_path]
    results = {}
    for row in report["cases"]:
        path = source / f"{row['case']}.json"
        if path.parent != source:
            raise ValueError("场景编号不能包含路径")
        result = verify_result(path)
        actual = (result.logical_digest, result.status, result.metrics.remaining_count,
                  result.metrics.t95_s, result.metrics.t100_s, result.metrics.navigation_yields)
        expected = tuple(row[key] for key in ("logical_digest", "status", "remaining_count", "t95_s", "t100_s"))
        expected += (row.get("navigation_yields", 0),)
        if actual != expected:
            raise ValueError(f"汇总与原始结果不一致 {path.name}")
        paths.append(path)
        results[row["case"]] = result
    repeat_path = source / "repeat-100.json"
    repeat = verify_result(repeat_path)
    repeat_matches = repeat.logical_digest == results["room-100"].logical_digest
    if repeat_matches != report["repeat_and_permutation_match"]:
        raise ValueError("重复运行记录与汇总不一致")
    paths.append(repeat_path)
    target.mkdir(parents=True, exist_ok=True)
    archive = target / "raw-results.zip"
    temporary = archive.with_suffix(".zip.tmp")
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as stream:
            for path in paths:
                stream.write(path, f"runs/{path.name}")
            files = list((ROOT / "src").rglob("*.py")) + list((ROOT / "tests").glob("*.py"))
            files += list((ROOT / "tests/fixtures").glob("*.json"))
            files += list((ROOT / "scripts").glob("*.py")) + list((ROOT / "scenarios").rglob("*.json"))
            files += list((ROOT / "docs").glob("*.md")) + list((ROOT / "docs").glob("*.json"))
            files += [ROOT / name for name in (
                "pyproject.toml", "requirements-core.lock", "requirements-dev.lock",
                "requirements-continuous.lock", "README.md", "experiments/matrix.json",
                "experiments/collect_evidence.py",
                "experiments/collect_continuous_evidence.py", "启动演示.cmd",
            )]
            for path in sorted(files):
                stream.write(path, f"source/{path.relative_to(ROOT).as_posix()}")
        if implementation_hash() != code_hash:
            raise ValueError("收集期间源代码发生变化")
        temporary.replace(archive)
    finally:
        temporary.unlink(missing_ok=True)
    atomic_write(target / "verification.json", dumps(report))
    evidence = {
        "implementation_hash": code_hash, "result_count": len(results) + 1,
        "all_raw_hashes_verified": True, "time_and_completion_metrics_verified": True,
        "repeat_and_permutation_match": repeat_matches,
        "all_scenarios_completed": report["complete"],
        "incomplete_cases": [key for key, result in results.items() if result.status != "completed"],
        "archive": archive.name, "archive_size_bytes": archive.stat().st_size,
        "archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
    }
    atomic_write(target / "evidence.json", dumps(evidence))
    print(dumps(evidence))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("input_dir")
    parser.add_argument("--output", default=str(ROOT / "experiments/continuous"))
    args = parser.parse_args()
    collect(args.input_dir, args.output)
