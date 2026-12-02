"""Member A command-line entry points. All numerical rules live in core."""

import argparse
import platform
import signal
import threading
import time
from pathlib import Path

from .application.calibration import calibrate_service_rate
from .application.experiment import atomic_write, run_matrix
from .application.scenarios import auditorium, bottleneck, classroom, verification_scene
from .core.generation import generate_population
from .core.simulation import initialize, run_headless
from .storage.codec import config_from_dict, dumps, loads, scenario_from_dict
from .storage.models import SimulationConfig, to_dict


def _read_scenario(path):
    return scenario_from_dict(loads(Path(path).read_text(encoding="utf-8-sig")))


def make_samples(output):
    output = Path(output)
    small = verification_scene()
    atomic_write(output / "single-person.json", dumps(small))
    atomic_write(output / "config-A.json", dumps(SimulationConfig()))
    invalid = to_dict(small)
    invalid["agents"].append(dict(invalid["agents"][0]))
    atomic_write(output / "invalid-duplicate-agent.json", dumps(invalid))
    engine = initialize(small)
    engine.step()
    atomic_write(output / "snapshot.json", dumps(engine.snapshot()))
    result = run_headless(small)
    atomic_write(output / "result.json", dumps(result))
    expected = {
        "single-person": {
            "status": "completed", "step_index": 4, "t95_s": 1.0, "t100_s": 1.0,
        },
        "invalid-duplicate-agent": {"valid": False, "codes": ["id", "occupied"]},
    }
    atomic_write(output / "expected.json", dumps(expected))
    for name, scene in (("classroom", classroom()), ("auditorium", auditorium()), ("bottleneck", bottleneck())):
        cells = None if name != "bottleneck" else [(x, y) for y in range(1, scene.height - 1) for x in range(1, 20)]
        atomic_write(output / f"{name}-200.json", dumps(generate_population(scene, 200, 10000, cells=cells)))
    from .application.scenarios import make_condition
    event_scene = make_condition({
        "condition_id": "exit-close", "layout": "auditorium", "population": 200,
        "event_comparison": True, "close_exit": True,
    }, 10000)
    atomic_write(output / "exit-close-200.json", dumps(event_scene))
    print(f"已生成接口和场景样例 {output.resolve()}")


def benchmark(output, *, repeats=3):
    from .application.scenarios import room
    import numpy
    rows = []
    for count in (200, 300):
        scene = generate_population(room(80, 60, exit_count=4, scenario_id=f"benchmark-{count}"), count, 10000)
        durations = []
        result = None
        for _ in range(repeats):
            start = time.perf_counter()
            result = run_headless(scene)
            durations.append(time.perf_counter() - start)
        rows.append({
            "population": count, "width": 80, "height": 60,
            "exit_count": len(scene.exits), "wall_seconds": durations,
            "logical_time_s": result.step_index * result.config.dt_s,
            "status": result.status, "remaining_count": result.metrics.remaining_count,
            "logical_digest": result.logical_digest,
        })
    document = {
        "python": platform.python_version(), "platform": platform.platform(),
        "processor": platform.processor(), "numpy": numpy.__version__,
        "mode": "headless", "repeats": repeats, "results": rows,
    }
    atomic_write(output, dumps(document))
    print(dumps(document))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="safeflow", description="SmartEvac 无界面引擎与配对实验")
    sub = parser.add_subparsers(dest="command", required=True)
    samples = sub.add_parser("samples", help="生成给成员 B 的接口与演示场景样例")
    samples.add_argument("--output", default="scenarios")
    run = sub.add_parser("run", help="运行冻结场景")
    run.add_argument("scenario")
    run.add_argument("--config")
    run.add_argument("--output", required=True)
    continuous = sub.add_parser("continuous", help="运行米制坐标、有限身体的连续空间模型")
    continuous.add_argument("scenario")
    continuous.add_argument("--config")
    continuous.add_argument("--source-dt", type=float, default=0.25)
    continuous.add_argument("--output", required=True)
    continuous.add_argument("--diagnostics", help="保存独立的诊断 CSV 目录")
    continuous_calibration = sub.add_parser("continuous-calibrate", help="标定连续运动出口服务率")
    continuous_calibration.add_argument("--width", type=float, default=1.0)
    continuous_calibration.add_argument("--scenario", help="按该场景的可移动人群组成标定")
    continuous_calibration.add_argument("--config", help="标定使用的连续运动配置")
    continuous_calibration.add_argument("--output", required=True)
    calibration = sub.add_parser("calibrate", help="标定独立饱和队列的出口服务率")
    calibration.add_argument("--width", type=int, default=1)
    calibration.add_argument("--output", required=True)
    experiment = sub.add_parser("experiment", help="运行或续跑冻结配对实验矩阵")
    experiment.add_argument("--matrix", default="experiments/matrix.json")
    experiment.add_argument("--output", required=True)
    experiment.add_argument("--development", action="store_true")
    experiment.add_argument("--resume", action="store_true")
    bench = sub.add_parser("benchmark", help="记录 200/300 人无界面性能")
    bench.add_argument("--output", default="docs/benchmark.json")
    bench.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args(argv)
    cancel = threading.Event()
    previous_handler = signal.signal(signal.SIGINT, lambda *_: cancel.set())
    try:
        if args.command == "samples":
            make_samples(args.output)
        elif args.command == "run":
            scenario = _read_scenario(args.scenario)
            config = config_from_dict(loads(Path(args.config).read_text(encoding="utf-8-sig"))) if args.config else SimulationConfig()
            result = run_headless(scenario, config, cancel)
            atomic_write(args.output, dumps(result))
            print(dumps({"status": result.status, "metrics": result.metrics, "logical_digest": result.logical_digest}))
            if result.status == "error":
                return 1
            if result.status == "cancelled":
                return 130
        elif args.command == "continuous":
            try:
                from .continuous import ContinuousConfig, from_grid_scenario, run_continuous_headless
            except ModuleNotFoundError as error:
                raise RuntimeError(
                    "请先用项目 Python 执行 -m pip install --no-deps -r requirements-continuous.lock"
                ) from error
            from .continuous.codec import config_from_dict as continuous_config
            from .continuous.codec import scenario_from_dict as continuous_scenario
            raw = loads(Path(args.scenario).read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict) and raw.get("schema_version") == "1.0":
                scenario = from_grid_scenario(scenario_from_dict(raw), source_dt_s=args.source_dt)
            else:
                scenario = continuous_scenario(raw)
            config = continuous_config(loads(Path(args.config).read_text(encoding="utf-8-sig"))) if args.config else ContinuousConfig()
            from .continuous.diagnostics import Diagnostics
            diagnostics = Diagnostics() if args.diagnostics else None
            result = run_continuous_headless(scenario, config, cancel, diagnostics=diagnostics)
            atomic_write(args.output, dumps(result))
            if diagnostics is not None:
                diagnostics.write(args.diagnostics, result)
            print(dumps({
                "model": result.config.movement_rule_version, "status": result.status,
                "step_index": result.step_index, "evacuated_count": result.metrics.evacuated_count,
                "remaining_count": result.metrics.remaining_count,
                "t95_s": result.metrics.t95_s, "t100_s": result.metrics.t100_s,
                "mean_congestion_switches": result.metrics.mean_congestion_switches,
                "logical_digest": result.logical_digest,
            }))
            if result.status == "error":
                return 1
            if result.status == "cancelled":
                return 130
        elif args.command == "continuous-calibrate":
            from .continuous.calibration import calibrate
            from .continuous.codec import config_from_dict as continuous_config, scenario_from_dict as continuous_scenario
            from .continuous.policies import population_profile
            profile = None
            if args.scenario:
                scene = continuous_scenario(loads(Path(args.scenario).read_text(encoding="utf-8-sig")))
                profile = population_profile(scene.agents)
            config = continuous_config(loads(Path(args.config).read_text(encoding="utf-8-sig"))) if args.config else None
            measured = calibrate(args.width, config=config, population=profile)
            atomic_write(args.output, dumps(measured))
            print(dumps(measured.rate))
        elif args.command == "calibrate":
            result = calibrate_service_rate(args.width)
            atomic_write(args.output, dumps(result))
            print(dumps(result.rate))
        elif args.command == "experiment":
            def progress(run):
                print(
                    f"{run.condition_id} seed={run.seed} strategy={run.strategy} "
                    f"status={run.result.status} T100={run.result.metrics.t100_s}",
                    flush=True,
                )
            manifest = run_matrix(args.matrix, args.output, development=args.development, resume=args.resume, cancel_token=cancel, progress=progress)
            print(f"已保存 {manifest['saved_runs']}/{manifest['expected_runs']} 次运行，完整完成 {manifest['complete']}")
            if manifest["cancelled"]:
                return 130
            if not manifest["complete"]:
                return 1
        elif args.command == "benchmark":
            if args.repeats <= 0:
                raise ValueError("重复次数必须大于零")
            benchmark(args.output, repeats=args.repeats)
    except (ValueError, OSError, RuntimeError) as error:
        parser.exit(2, f"运行失败 {error}\n")
    finally:
        signal.signal(signal.SIGINT, previous_handler)
    return 0
