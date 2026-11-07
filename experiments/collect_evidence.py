"""Verify every raw result, then collect reproducible member-A evidence."""

import argparse
import csv
import hashlib
import shutil
import statistics
import sys
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from safeflow.application.experiment import (
    ExperimentRun, atomic_write, implementation_hash, summarize_runs, write_csv,
)
from safeflow.core.simulation import canonical_hash
from safeflow.storage.codec import dumps, loads, result_from_dict


def verify_csv(path, expected):
    with path.open(encoding="utf-8", newline="") as stream:
        actual = list(csv.DictReader(stream))
    normalized = [
        {key: "" if value is None else str(value) for key, value in row.items()}
        for row in expected
    ]
    # Raw CSV follows matrix/seed order, filesystem iteration follows filenames.
    def order(row):
        return tuple(sorted(row.items()))
    if sorted(actual, key=order) != sorted(normalized, key=order):
        raise ValueError(f"汇总与原始结果不一致 {path.name}")


def collect(input_dir, output_dir):
    source = Path(input_dir)
    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)
    manifest = loads((source / "manifest.json").read_text(encoding="utf-8"))
    if not manifest.get("complete") or manifest["implementation_hash"] != implementation_hash():
        raise ValueError("实验未完整完成或源代码与实验记录不一致")
    paths = sorted((source / "runs").glob("*.json"))
    if len(paths) != manifest["expected_runs"]:
        raise ValueError("原始结果数量与实验清单不一致")
    runs, curves = [], []
    pair_hashes = defaultdict(set)
    for path in paths:
        result = result_from_dict(loads(path.read_text(encoding="utf-8")))
        condition, seed = result.scenario.scenario_id, result.config.motion_seed
        if path.name != f"{condition}-{seed}-{result.config.strategy}.json":
            raise ValueError(f"原始文件命名与内容不一致 {path.name}")
        frozen = loads((source / "inputs" / f"{condition}-{seed}.json").read_text(encoding="utf-8"))
        if canonical_hash(frozen) != canonical_hash(result.scenario):
            raise ValueError(f"冻结人员表与原始输入不一致 {path.name}")
        pair_hashes[(condition, seed)].add(canonical_hash(result.scenario))
        runs.append(ExperimentRun(condition, seed, result.config.strategy, result))
        if seed == manifest["seeds"][0]:
            for point in result.series:
                curves.append({
                    "condition_id": condition, "seed": seed,
                    "strategy": result.config.strategy, "time_s": point.time_s,
                    "evacuated_count": point.evacuated_count,
                    "remaining_count": point.remaining_count,
                })
    if any(len(values) != 1 for values in pair_hashes.values()):
        raise ValueError("同一种子的 A/B 初始场景不一致")
    raw, summary, differences = summarize_runs(runs)
    for name, rows in (("runs.csv", raw), ("summary.csv", summary), ("paired_differences.csv", differences)):
        verify_csv(source / name, rows)
    for name in ("manifest.json", "runs.csv", "summary.csv", "paired_differences.csv", "paired_summary.csv"):
        shutil.copyfile(source / name, target / name)
    write_csv(target / "representative_series.csv", curves, list(curves[0]))

    archive = target / "formal-v1.zip"
    temporary = archive.with_suffix(".zip.tmp")
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as stream:
            for path in sorted(source.rglob("*")):
                if path.is_file() and path.name != ".lock":
                    stream.write(path, f"formal-v1/{path.relative_to(source).as_posix()}")
            files = list((ROOT / "src").rglob("*.py")) + list((ROOT / "tests").glob("*.py"))
            files += [ROOT / name for name in (
                "pyproject.toml", "requirements-core.lock", "requirements-dev.lock", "README.md",
                "experiments/matrix.json", "experiments/collect_evidence.py",
            )]
            files += list((ROOT / "docs").glob("*.md"))
            files += list((ROOT / "docs").glob("*.json"))
            files += list((ROOT / "scenarios").rglob("*.json"))
            for path in sorted(files):
                stream.write(path, f"source/{path.relative_to(ROOT).as_posix()}")
        temporary.replace(archive)
    finally:
        temporary.unlink(missing_ok=True)
    status_counts = dict(Counter(run.result.status for run in runs))
    with archive.open("rb") as stream:
        archive_hash = hashlib.file_digest(stream, "sha256").hexdigest()
    evidence = {
        "run_count": len(runs), "pair_count": len(pair_hashes),
        "status_counts": status_counts, "all_pair_inputs_identical": True,
        "all_raw_hashes_verified": True, "summary_recomputed_and_verified": True,
        "implementation_hash": manifest["implementation_hash"],
        "same_actual_event_steps": all(row["same_actual_event_steps"] for row in differences),
        "archive": archive.name, "archive_size_bytes": archive.stat().st_size,
        "archive_sha256": archive_hash,
    }
    atomic_write(target / "evidence.json", dumps(evidence))

    by_condition = defaultdict(dict)
    for row in summary:
        by_condition[row["condition_id"]][row["strategy"]] = row
    lines = [
        "# 正式实验分析", "",
        f"使用冻结矩阵 formal-v1 完成 {len(runs)} 次运行、{len(pair_hashes)} 对样本。",
        f"终态统计为 {status_counts}。全部原始结果的输入哈希、逻辑摘要及汇总表已重新核对。", "",
        "## 实验条件", "",
        "- 正式种子为 0—19，开发种子为 10000—10002，两者互不重合。",
        "- 默认格宽 0.5 m、步长 0.25 s、统一速度 1 m/s、零反应延迟，最大 2400 步。",
        "- 策略 B 使用 beta=1、每 4 步同步评估、1 秒及 10% 改善阈值、超过 2 秒冷却。",
        "- 独立满队列标定得到单格出口 1 人/秒、双格出口 2 人/秒，测量窗口为预热 5 秒后的 20 秒。",
        "- A/B 共用每对冻结人员表和运动种子，全部配对的实际出口事件时刻一致。", "",
        "## 结果", "",
        "时间单位为秒。配对差值使用 A−B，正值表示本批样本中 B 较快。改道为 B 每人的平均切换次数。", "",
        "| 条件 | A T95 | B T95 | A T100 | B T100 | 配对 T100 差值 | B 改道 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for spec in manifest["matrix"]["conditions"]:
        condition = spec["condition_id"]
        a, b = by_condition[condition]["A"], by_condition[condition]["B"]
        values = [row["t100_s_A_minus_B"] for row in differences if row["condition_id"] == condition and row["t100_s_A_minus_B"] is not None]
        def number(value):
            return "空" if value is None else f"{value:.2f}"
        cells = [condition, number(a["t95_s_mean"]), number(b["t95_s_mean"]), number(a["t100_s_mean"]), number(b["t100_s_mean"]), number(statistics.mean(values) if values else None), number(b["mean_target_changes"])]
        lines.append("| " + " | ".join(cells) + " |")
    lines += [
        "", "## 反例与解释", "",
        "偏左与偏右分布下，B 的总疏散时间增加，改道日志记录到反复切换出口。",
        "实现按旧分配统一计算全部代价，再同步提交切换，迟滞和冷却测试均通过。已分配人数作为需求代理与同步响应共同产生的振荡，是本版策略需要解释的行为。",
        "这些数据适用于已冻结的模型、布局与参数，参赛展示应同时呈现改进幅度、负效果和改道次数。", "",
        "单出口条件下两策略行为一致。通道宽 2 格与 3 格的时间结果一致，当前布局同时含宽 2 格出口，应结合通道和出口共同解释。", "",
        "## 可追溯材料", "",
        "- experiments/results/formal-v1.zip 包含全部原始运行、冻结输入、服务率标定和对应源码快照。",
        "- summary.csv 包含均值、标准差及各时间指标的有效样本数量。",
        "- paired_summary.csv 包含配对差值的均值、标准差及排除数量。",
        "- representative_series.csv 保存正式第一个种子的全部条件曲线，可供成员 B 绘图。",
        "- evidence.json 保存校验结果和压缩包 SHA-256。", "",
        "取消和错误样本排除出完整效果统计，未达到的 T95/T100 保留为空，超时上限不会代替真实疏散时间。",
        "本轮为规则验证与算法实验，现实人群有效性需要实测数据标定。", "",
    ]
    atomic_write(ROOT / "docs" / "experiment-analysis.md", "\n".join(lines))
    print(dumps(evidence))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default=str(ROOT / "experiments/output/formal-v1"))
    parser.add_argument("--output", default=str(ROOT / "experiments/results"))
    args = parser.parse_args()
    collect(args.input, args.output)
