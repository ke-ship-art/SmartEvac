"""Create a traceable engine report while batches run and after acceptance."""

import argparse
from collections import Counter, defaultdict
import csv
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from safeflow.application.experiment import atomic_write, implementation_hash
from safeflow.storage.codec import dumps, loads


def read_json(path, default=None):
    return loads(path.read_text(encoding="utf-8")) if path.exists() else default


def stage_rows(source, name):
    folder = source / name
    manifest = read_json(folder / "manifest.json", {})
    if manifest.get("complete"):
        with (folder / "runs.csv").open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
    else:
        rows = [read_json(path) for path in sorted((folder / "runs").glob("*.meta.json"))]
    for row in rows:
        for field in ("t95_s", "t100_s", "mean_switches", "p95_switches", "wall_seconds"):
            row[field] = float(row[field]) if row.get(field) not in (None, "") else None
    return {"stage": name, "complete": bool(manifest.get("complete")), "rows": rows}


def summarize(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["condition_id"], row["variant"]].append(row)
    result = []
    for (condition, variant), group in sorted(groups.items()):
        t95 = [row["t95_s"] for row in group if row["t95_s"] is not None]
        t100 = [row["t100_s"] for row in group if row["status"] == "completed" and row["t100_s"] is not None]
        result.append({"condition_id": condition, "variant": variant, "count": len(group),
                       "statuses": dict(Counter(row["status"] for row in group)),
                       "t95_valid_n": len(t95), "t95_valid_mean_s": statistics.mean(t95) if t95 else None,
                       "t100_completed_n": len(t100), "t100_completed_mean_s": statistics.mean(t100) if t100 else None,
                       "mean_switches_max": max(row["mean_switches"] for row in group),
                       "reused_count": sum(bool(row.get("reused_from")) for row in group)})
    return result


def format_metric(value, count):
    return f"{value:.2f} / {count}" if value is not None else f"— / {count}"


def capacity_comparisons(rows):
    indexed = {(row["condition_id"], int(row["seed"]), row["variant"]): row for row in rows}
    groups = defaultdict(list)
    for row in rows:
        if row["variant"] == "B-v2":
            groups[row["condition_id"]].append(row)
    comparisons = []
    for condition, candidates in sorted(groups.items()):
        for reference in ("capacity", "capacity-safe"):
            pairs = [(candidate, indexed[condition, int(candidate["seed"]), reference]) for candidate in candidates]
            comparison = {"condition_id": condition, "reference": reference, "sample_count": len(pairs),
                          "all_completed": all(candidate["status"] == baseline["status"] == "completed"
                                               for candidate, baseline in pairs)}
            for metric in ("t95_s", "t100_s"):
                ratios = [(candidate[metric] - baseline[metric]) / baseline[metric]
                          for candidate, baseline in pairs
                          if candidate[metric] is not None and baseline[metric] is not None and baseline[metric] > 0]
                comparison[f"{metric}_valid_n"] = len(ratios)
                comparison[f"{metric}_mean_relative"] = statistics.mean(ratios) if ratios else None
            comparisons.append(comparison)
    return comparisons


def analyze(source, output):
    source = Path(source)
    identity = read_json(source / "identity.json", {})
    historical = identity.get("source_hash") != implementation_hash()
    baseline = read_json(ROOT / "docs/strategy-v2/baseline-manifest.json", {})
    if historical and (identity.get("source_hash") != baseline.get("source_hash")
                       or identity.get("recipe_hash") != baseline.get("recipe_hash")):
        raise ValueError("分析目录既不属于当前实现，也不匹配已登记的历史基线")
    frozen = read_json(source / "candidate-frozen.json")
    stages = [stage_rows(source, name) for name in ("mechanisms", "scan", "review")]
    if frozen:
        stages.append(stage_rows(source, "holdout-h1"))
    decision = read_json(source / "delivery-decision.json")
    acceptance = read_json(source / "acceptance-result.json") if frozen else None
    release = read_json(ROOT / "docs/engine-release-status.json", {})
    pressure_dir = "experiments/continuous-release" if historical else release.get("verification_directory", "experiments/continuous-release")
    pressure = read_json(ROOT / pressure_dir / "verification.json", {})
    tests = baseline.get("tests", {}) if historical else read_json(ROOT / "docs/engine-test-results.json", {})
    latest = next((stage for stage in reversed(stages) if stage["rows"]), {"stage": "none", "rows": []})
    aggregates = summarize(latest["rows"])
    mechanism_summary = summarize(stages[0]["rows"])
    capacity_pairs = capacity_comparisons(stages[0]["rows"])
    document = {"source_hash": identity["source_hash"], "recipe_hash": identity.get("recipe_hash"),
                "model": pressure.get("model"), "study_finished": decision is not None,
                "decision": decision, "acceptance": acceptance, "frozen_candidate": frozen,
                "stages": [{"stage": stage["stage"], "complete": stage["complete"],
                            "saved_runs": len(stage["rows"]), "statuses": dict(Counter(row["status"] for row in stage["rows"]))}
                           for stage in stages], "latest_stage": latest["stage"], "aggregates": aggregates,
                "mechanism_summary": mechanism_summary, "capacity_comparisons": capacity_pairs}
    lines = ["# 连续引擎优化与实验分析", "", f"运动模型 `{pressure.get('model', '待收集')}`，源码摘要 `{identity['source_hash']}`。", "",
             f"实验状态为{'已结束' if decision else '运行中'}，最近有数据的阶段为 `{latest['stage']}`。", "",
             "## 运动与接口验收", "",
             f"自动测试 {tests.get('passed', '待核对')} 项，参数子用例 {tests.get('parameter_subtests_passed', '待核对')} 项。",
             f"压力与回归场景 {len(pressure.get('cases', []))} 个，全部完成标记为 `{pressure.get('complete', False)}`，百人重复及人员表排列一致标记为 `{pressure.get('repeat_and_permutation_match', False)}`。", "",
             "V3 修复了墙角数值安全间隙导致合法离墙位移被拒绝的问题。接触路径检查保留当前实际间距，终点检查约束间距下界。两个墙角单人回归均在 1.9 秒离场，原三人滞留回归在 22.1 秒离场。", "",
             "| 压力场景 | 人数 | 状态 | 剩余 | T95，秒 | T100，秒 | 实际计算，秒 |", "| --- | ---: | --- | ---: | ---: | ---: | ---: |"]
    for row in pressure.get("cases", []):
        lines.append(f"| {row['case']} | {row['population']} | {row['status']} | {row['remaining_count']} | {row['t95_s']} | {row['t100_s']} | {row['wall_seconds']:.2f} |")
    lines += ["", "实际计算耗时包含当时的并行研究负载，仿真时间由固定逻辑步推进。跨线程调度、暂停与显示频率通过引擎接口解耦。", "",
              "## 机制与参数开发", "",
              "格网历史对照包含 A、C0、对齐首次门槛 C1、自然错峰、C2、C3 和容量分配，覆盖四个重点条件及五个 D1 种子。C0 逐次校验完整逻辑摘要，复现历史 B-v1。", "",
              "C1 与自然错峰分别保留共同首切门槛和提前首切效应。容量初始化与安全容量对照用于区分初始分配收益和在线改道收益。C2/C3 的近区受阻代理需要结合全出口分配与流量解释。", "",
              "连续开发采用三个 D1 种子，参数扫描采用 12 组、四个重点条件和五个 D2 种子。参数维度为拥堵权重 0.25/0.5/1、评估周期 1/2 秒及冷却 2/5 秒，相对阈值固定 0.1。计算预算裁剪在 H1 开始前确定。", "",
              "V2 开发中 240 次候选运行全部离场，最近出口基线有两个墙角滞留样本，原结论判为未通过。完整开发记录保存在 `experiments/continuous-v2-development`。V3 使用重新标定、重新执行的开发结果进行筛选。", "",
              "### V3 机制对照", "", "| 条件 | 机制 | 完成/样本 | T100 完成均值，秒 | 每次平均改道最大值 |", "| --- | --- | ---: | ---: | ---: | ---: |"]
    for row in mechanism_summary:
        value = row["t100_completed_mean_s"]
        value_text = f"{value:.2f}" if value is not None else "空值"
        lines.append(f"| {row['condition_id']} | {row['variant']} | {row['statuses'].get('completed', 0)}/{row['count']} | {value_text} | {row['mean_switches_max']:.3f} |")
    lines += ["", "### 开发种子 10010 的初始分配", "", "| 条件 | 机制 | 各出口初始人数 |", "| --- | --- | --- |"]
    for row in stages[0]["rows"]:
        if int(row["seed"]) != 10010:
            continue
        path = source / "mechanisms/runs" / f"{row['condition_id']}-10010-{row['variant']}.json"
        result = read_json(path)
        counts = dict(sorted(Counter(target for _, target in result["initial_targets"]).items()))
        lines.append(f"| {row['condition_id']} | {row['variant']} | {counts} |")
    lines += ["", "### D1 默认 B-v2 相对静态容量策略", "",
              "以下使用相同人员表的三个开发种子，逐对计算 (TB2−T静态)/T静态 后取均值，负值表示 B-v2 用时较短。D1 默认 B-v2 的参数与最终冻结候选分别记录。本表用于机制分析，H1 评价完整策略相对 A 的差异，其中同时包含初始分配和在线行为。", "",
              "| 条件 | 静态参照 | 样本 | 全部完成配对 | T95 平均差异 / 有效数 | T100 平均差异 / 有效数 |",
              "| --- | --- | ---: | --- | ---: | ---: |"]
    for row in capacity_pairs:
        values = []
        for metric in ("t95_s", "t100_s"):
            value = row[f"{metric}_mean_relative"]
            values.append(f"{value:.2%} / {row[f'{metric}_valid_n']}" if value is not None else "空值 / 0")
        lines.append(f"| {row['condition_id']} | {row['reference']} | {row['sample_count']} | {row['all_completed']} | {values[0]} | {values[1]} |")
    lines += ["", "静态容量分配的收益和在线修订的额外差异分别由上述对照体现。三个开发种子的估计用于说明当前观察，稳定性结论依照完整独立验证的预设门槛。", "",
              "## 阶段覆盖", "", "| 阶段 | 已保存运行 | 完整阶段 | 各终态数量 |", "| --- | ---: | --- | --- |"]
    for stage in document["stages"]:
        lines.append(f"| {stage['stage']} | {stage['saved_runs']} | {stage['complete']} | {stage['statuses']} |")
    lines += ["", f"## {latest['stage']} 条件汇总", "",
              "时间列显示有效样本均值与有效数量。完成率、终态和样本分母同时保留，未完成样本使对应验收门槛失败。", "",
              "| 条件 | 策略 | 完成/样本 | T95 均值/有效数 | T100 均值/完成数 | 每次平均改道最大值 |", "| --- | --- | ---: | ---: | ---: | ---: |"]
    for row in aggregates:
        lines.append(f"| {row['condition_id']} | {row['variant']} | {row['statuses'].get('completed', 0)}/{row['count']} | {format_metric(row['t95_valid_mean_s'], row['t95_valid_n'])} | {format_metric(row['t100_completed_mean_s'], row['t100_completed_n'])} | {row['mean_switches_max']:.3f} |")
    lines += ["", "## 独立验证与推荐", "",
              "H1 在候选与参数冻结后执行 A、B-v1 和一个 B-v2，覆盖 13 个唯一条件、每条件 30 个种子。E5-200 使用 E3-uniform 别名。单出口的完全等价结果和同输入同源码结果通过摘要核验复用，复用来源逐次记录。", "",
              "每对采用 r=(T候选−TA)/TA。逐对比值求均值，T95 与 T100 分别评价。固定种子 20261108、10000 次配对 bootstrap 计算均值双侧 95% 区间。逐条件检查 5% 区间上界、20% 单种子退化、偏置场景至少 5% 收益和改道稳定门槛。", ""]
    if acceptance:
        lines += [f"候选 `{acceptance['variant']}` 总体验收为 `{acceptance['passed']}`。", "",
                  "| 条件 | 样本 | 全部完成配对 | T100 平均 r | T100 r 的 95% 区间 | 通过 |", "| --- | ---: | --- | ---: | --- | --- |"]
        for row in acceptance["conditions"]:
            mean = row["t100_s_mean_relative"]
            interval = row.get("t100_s_ci95")
            mean_text = f"{mean:.2%}" if mean is not None else "空值"
            interval_text = f"[{interval[0]:.2%}, {interval[1]:.2%}]" if interval else "空值"
            lines.append(f"| {row['condition_id']} | {row['sample_count']} | {row['completed_pairs']} | {mean_text} | {interval_text} | {row['passed']} |")
    else:
        lines.append("H1 验收结论尚未产生，策略状态保留为开发候选。")
    if decision:
        lines += ["", f"最终推荐为 `{decision['recommended']}`，候选通过标记为 `{decision['candidate_passed']}`。"]
    lines += ["", "此验收评价容量初始分配与在线调节的完整组合策略。H1 相对 A 的改善包含两个部分，在线层增量仍需同初始分配的配对对照。补充分析与当前实现修订见 `docs/strategy-v2/decision-log.md`。"]
    lines += ["", "## 适用范围与后续交接", "",
              "服务率来自组合运动模型的独立饱和队列，真实人群预测需要现场标定。带标定的策略当前要求统一正速度与统一身体半径。距离下界忽略障碍，对向计数记录运动意向，区域进出按采样成员差统计。", "",
              "本机源码、便携运行和研究脚本分别记录摘要。H1 的 B-v2 决策日志保留接受与拒绝请求，取消和中断尝试另行归档。成员 B 继续完成界面联调、图表交叉复核和另一台 Windows 电脑验收。", ""]
    output = Path(output)
    atomic_write(output, "\n".join(lines))
    atomic_write(output.with_suffix(".json"), dumps(document))
    print(dumps({"output": str(output), "study_finished": document["study_finished"], "latest_stage": latest["stage"]}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("input_dir")
    parser.add_argument("--output", default=str(ROOT / "docs/engine-optimization-analysis.md"))
    args = parser.parse_args()
    analyze(args.input_dir, args.output)
