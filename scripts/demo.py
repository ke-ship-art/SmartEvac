"""Console demonstration of the member-A engine using frozen paired inputs."""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from safeflow.application.experiment import FrozenExperimentInput, run_paired_experiment
from safeflow.storage.codec import config_from_dict, loads, result_from_dict, scenario_from_dict


def read_json(path):
    return loads(path.read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser(description="成员 A 引擎控制台示例")
    parser.add_argument("--console", action="store_true", help="使用控制台演示")
    parser.add_argument("--smoke-test", action="store_true")
    parser.add_argument("--model", choices=("continuous", "grid"), default="continuous")
    args = parser.parse_args()
    if args.model == "continuous":
        return continuous_demo(args.smoke_test)
    samples = ROOT / "scenarios" / "paired"
    scenario = scenario_from_dict(read_json(samples / "scenario.json"))
    configs = tuple(
        config_from_dict(read_json(samples / f"config-{strategy}.json"))
        for strategy in ("A", "B")
    )
    case = FrozenExperimentInput("engine-demo", configs[0].motion_seed, scenario, configs)
    print("SmartEvac 成员 A 引擎示例", flush=True)
    print(f"地图 {scenario.width}×{scenario.height} 格，{len(scenario.agents)} 人，{len(scenario.exits)} 个出口")
    print(f"逻辑步长 {configs[0].dt_s} 秒，运动种子 {case.seed}")
    print("两种策略使用同一份冻结人员表。\n", flush=True)

    def show_result(run):
        result = run.result
        metrics = result.metrics
        print(f"策略 {run.strategy} 计算完成", flush=True)
        print(f"  终止状态 {result.status}，运行 {result.step_index} 步")
        print(f"  已离场 {metrics.evacuated_count} 人，剩余 {metrics.remaining_count} 人")
        print(f"  T95 {metrics.t95_s} 秒，T100 {metrics.t100_s} 秒")
        print(f"  平均阻塞等待 {metrics.mean_blocked_wait_s:.2f} 秒")
        print(f"  最大局部密度 {metrics.max_local_density_per_m2:.2f} 人/平方米")
        print(f"  每人平均改道 {metrics.mean_target_changes:.2f} 次")
        print(f"  逻辑结果摘要 {result.logical_digest}\n", flush=True)
        if args.smoke_test:
            reference = result_from_dict(read_json(samples / f"result-{run.strategy}.json"))
            if result.logical_digest != reference.logical_digest:
                raise RuntimeError(f"策略 {run.strategy} 的结果与冻结验证样例不一致")

    experiment = run_paired_experiment((case,), on_result=show_result)
    if any(run.result.status != "completed" for run in experiment.runs):
        return 1
    print("引擎计算结束，人数守恒检查通过。")
    if args.smoke_test:
        print("两种策略的逻辑摘要均与正式验证样例一致。")
    return 0


def continuous_demo(smoke_test=False):
    from safeflow.application.experiment import atomic_write
    from safeflow.continuous import (
        AgentInit, ContinuousScenario, Exit, initialize_continuous,
    )
    from safeflow.continuous.codec import scenario_from_dict as continuous_scenario
    from safeflow.continuous.codec import config_from_dict as continuous_config
    from safeflow.storage.codec import dumps
    if smoke_test:
        scenario = ContinuousScenario(
            "free-speed", "自由行走速度验证", 40.0, 4.0, (),
            (Exit("right", "right", 1.0, 3.0),),
            (AgentInit("a", 1.0, 2.0, 1.3),),
        )
    else:
        scenario = continuous_scenario(read_json(ROOT / "scenarios" / "continuous" / "classroom-200.json"))
    config = None
    config_path = ROOT / "scenarios/continuous/demo-config.json"
    if not smoke_test and config_path.exists():
        config = continuous_config(read_json(config_path))
    engine = initialize_continuous(scenario, config)
    print(f"SmartEvac 连续空间引擎 {engine.config.movement_rule_version}", flush=True)
    print(f"地图 {scenario.width_m:g}×{scenario.height_m:g} 米，{len(scenario.agents)} 人")
    print(f"身体半径 {scenario.agents[0].radius_m:g} 米，时间步长 {engine.config.dt_s:g} 秒")
    print(f"出口策略 {engine.config.exit_policy}，位置和速度使用米制浮点数。\n", flush=True)
    speed_verified = False
    try:
        while not engine.finished:
            engine.step()
            if engine.step_index % round(5.0 / engine.config.dt_s) == 0:
                snapshot = engine.snapshot()
                print(f"仿真时间 {snapshot.time_s:.1f} 秒，已离场 {snapshot.evacuated_count}，剩余 {len(snapshot.active_positions)}", flush=True)
                if smoke_test and engine.step_index == round(5.0 / engine.config.dt_s):
                    position = snapshot.active_positions[0]
                    if abs(position.x_m - 7.5) > 1e-8 or abs(position.vx_m_s - 1.3) > 1e-8:
                        raise RuntimeError("自由行走速度验证失败")
                    speed_verified = True
                    engine.cancel()
    except KeyboardInterrupt:
        engine.cancel()
    result = engine.result()
    print(f"\n终止状态 {result.status}，剩余 {result.metrics.remaining_count} 人")
    print(f"T95 {result.metrics.t95_s} 秒，T100 {result.metrics.t100_s} 秒")
    print(f"导航退让启动 {result.metrics.navigation_yields} 次")
    print(f"每人平均主动改道 {result.metrics.mean_congestion_switches:.3f} 次")
    print(f"逻辑摘要 {result.logical_digest}")
    if smoke_test:
        if not speed_verified:
            raise RuntimeError("速度核对未完成，请查看引擎终止状态")
        print("已验证 5 秒行走 6.5 米，实际速度为 1.3 米/秒。")
    else:
        path = ROOT / "experiments" / "output" / "continuous-demo" / "result.json"
        atomic_write(path, dumps(result))
        print(f"完整结果已保存到 {path}")
    if not smoke_test and result.status == "cancelled":
        return 130
    return 0 if smoke_test or result.status == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
