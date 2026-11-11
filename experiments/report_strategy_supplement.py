"""Report retrospective ablation, observed switch limits and existing cooldown sensitivity."""

import argparse
from collections import Counter
from dataclasses import replace
import csv
import io
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "experiments")]

from safeflow.application.experiment import atomic_write, write_csv
from safeflow.continuous.codec import result_from_dict
from safeflow.storage.codec import dumps, loads
from supplement_strategy_attribution import analyze


def report(source, archive_path, output):
    source, output = Path(source), Path(output)
    data = loads((source / "analysis.json").read_text(encoding="utf-8"))
    protocol = data["protocol"]
    counts = {condition: Counter() for condition in protocol["conditions"]}
    participants = {condition: {"people": 0, "at_budget": 0} for condition in counts}
    with zipfile.ZipFile(archive_path) as archive:
        for pair in data["pairs"]:
            condition, seed = pair["condition_id"], pair["seed"]
            prefix = f"research/holdout-h1/runs/{condition}-{seed}-p09"
            online = result_from_dict(loads(archive.read(prefix + ".json").decode("utf-8")))
            static_path = source / "runs" / f"{condition}-{seed}-capacity-safe.json"
            static = result_from_dict(loads(static_path.read_text(encoding="utf-8")))
            if static.logical_digest != pair["static_digest"] or online.logical_digest != pair["online_digest"]:
                raise ValueError("原始结果与补充分析索引不一致")
            if static.initial_targets != online.initial_targets or static.scenario != online.scenario:
                raise ValueError("配对人员表或初始分配不一致")
            if static.config != replace(online.config, exit_policy="capacity-safe"):
                raise ValueError("配对配置包含策略以外的差异")
            if static.source_hash != protocol["source_hash"] or online.source_hash != protocol["source_hash"]:
                raise ValueError("归因对照混用了引擎实现")
            for metric in ("t95_s", "t100_s"):
                if pair[metric] != getattr(static.metrics, metric) or pair["online_" + metric] != getattr(online.metrics, metric):
                    raise ValueError("原始离场时间与索引不一致")
            if pair["static_status"] != static.status or pair["online_status"] != online.status:
                raise ValueError("原始终态与索引不一致")
            participants[condition]["people"] += len(online.agent_summaries)
            participants[condition]["at_budget"] += sum(agent.congestion_switches >= 2 for agent in online.agent_summaries)
            with archive.open(prefix + ".diagnostics/switch_events.csv") as stream:
                for row in csv.DictReader(io.TextIOWrapper(stream, encoding="utf-8")):
                    counts[condition][row["reason"]] += 1
    expected_pairs = {(condition, seed) for condition in protocol["conditions"] for seed in protocol["seeds"]}
    if len(data["pairs"]) != len(expected_pairs) or {(row["condition_id"], row["seed"]) for row in data["pairs"]} != expected_pairs:
        raise ValueError("补充分析没有覆盖冻结的全部配对")
    if analyze(data["pairs"]) != data["summary"]:
        raise ValueError("汇总与逐次配对数据不一致")
    scan = ROOT / "experiments/engine-optimization/scan"
    manifest = loads((scan / "manifest.json").read_text(encoding="utf-8"))
    params = {variant: values for variant, _, values in manifest["variants"]}
    if params["p08"] != {**params["p09"], "cooldown_s": 2.0}:
        raise ValueError("现有冷却对照不是单参数变化")
    with (scan / "runs.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    baseline = {(row["condition_id"], row["seed"]): row for row in rows if row["variant"] == "p08"}
    cooling = []
    for row in rows:
        if row["variant"] == "p09":
            before = baseline[row["condition_id"], row["seed"]]
            cooling.append({"condition_id": row["condition_id"], "seed": int(row["seed"]),
                            "static_status": before["status"], "online_status": row["status"],
                            **{metric: float(before[metric]) if before[metric] else None for metric in ("t95_s", "t100_s")},
                            **{"online_" + metric: float(row[metric]) if row[metric] else None for metric in ("t95_s", "t100_s")}})
    cooldown_summary = [entry for entry in analyze(cooling) if entry["pairs"]]
    summary = {"protocol": protocol, "summary": data["summary"], "pairs": data["pairs"],
               "decision_counts": {key: dict(value) for key, value in counts.items()},
               "budget_occupancy": participants,
               "q5_interpretation": "hard budget enforces the switch-count bound; this is a contract, not evidence of unconstrained stability",
               "cooldown_comparison": {"source": "existing D2 scan", "seeds": manifest["seeds"],
                                       "comparison": "5 seconds versus 2 seconds, other parameters identical",
                                       "new_simulations": 0, "summary": cooldown_summary},
               "scope": "five pairs per condition; retrospective exploratory analysis, not a new independent holdout"}
    output.mkdir(parents=True, exist_ok=True)
    atomic_write(output / "analysis.json", dumps(summary))
    atomic_write(output / "protocol.json", dumps(protocol))
    write_csv(output / "pairs.csv", data["pairs"], list(data["pairs"][0]))
    with zipfile.ZipFile(output / "raw-results.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted((source / "runs").glob("*.json")):
            archive.write(path, "runs/" + path.name)
        archive.write(source / "protocol.json", "protocol.json")
    lines = ["# 冻结 B-v2 的在线层补充分析", "",
             "采用旧版冻结引擎，补算 45 份 capacity-safe 结果。九类多出口条件各取五个等间隔 H1 种子，B-v2 使用原 p09 结果。每对只改变出口策略，人员表、运动参数、服务率和初始出口分配均一致。", "",
             "这是一项对既有验证集的回顾性补充分析。每条件五对样本的区间仅用于探索，不作为新的独立验证结论。", "",
             "| 条件 | 完成配对 | B-v2 相对静态 T100 差异 | 配对均值 95% 区间 |",
             "| --- | ---: | ---: | --- |"]
    for row in data["summary"]:
        interval = row["t100_s_ci95"]
        lines.append(f"| {row['condition_id']} | {row['pairs']} | {row['t100_s_mean_relative']:.2%} | [{interval[0]:.2%}, {interval[1]:.2%}] |")
    lines += ["", "负值表示在线策略更快。初始容量分配与在线增量应分别报告，以上差异使用同一批次的冻结 p09 配对，不能与三个 D1 种子的默认参数表混用。", "",
              "Q5 的次数界限受每人两次硬预算保证。拒绝请求和用时差异提供额外观察，次数达标按执行契约解释。预算扩大后的广泛敏感性尚未验证。", "",
              "| 条件 | 人数合计 | 达到两次预算的人数 | 因预算拒绝的请求 | 因冷却拒绝的请求 |",
              "| --- | ---: | ---: | ---: | ---: |"]
    for condition in protocol["conditions"]:
        people, decisions = participants[condition], counts[condition]
        lines.append(f"| {condition} | {people['people']} | {people['at_budget']} | {decisions['switch_budget']} | {decisions['cooldown']} |")
    lines += ["", "本次 45 个运行的记录中，预算拒绝与冷却拒绝均为零。次数硬界限成立，但这些样本的低切换量不能直接归因于预算拦截。冷却参数还会改变首次评估门槛，下表反映整个参数的效应，无法单独识别切换后冷却的贡献。"]
    lines += ["", "复用既有 D2 扫描，比较冷却 5 秒与 2 秒，其他参数一致。每条件五个开发种子，补充读取产生零次新仿真。", "",
              "| 条件 | T100 平均差异 | 95% 区间 |", "| --- | ---: | --- |"]
    for row in cooldown_summary:
        interval = row["t100_s_ci95"]
        lines.append(f"| {row['condition_id']} | {row['t100_s_mean_relative']:.2%} | [{interval[0]:.2%}, {interval[1]:.2%}] |")
    atomic_write(output / "analysis.md", "\n".join(lines) + "\n")
    print(dumps({"output": str(output), "verified_pairs": len(data["pairs"]), "cooldown_pairs_reused": len(cooling)}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT / "experiments/output/strategy-attribution-v3")
    parser.add_argument("--archive", type=Path, default=ROOT / "experiments/engine-optimization/raw-results.zip")
    parser.add_argument("--output", type=Path, default=ROOT / "experiments/strategy-v2/attribution")
    args = parser.parse_args()
    report(args.source, args.archive, args.output)
