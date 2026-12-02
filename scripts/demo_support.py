"""Input adaptation and immutable messages shared by the demonstration modes."""

from dataclasses import dataclass, replace
import math
from pathlib import Path
import queue
import sys
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from safeflow.continuous.codec import config_from_dict, scenario_from_dict
from safeflow.storage.codec import loads


def load_inputs(scenario_path, config_path, policy):
    scenario = (scenario_from_dict(loads(Path(scenario_path).read_text(encoding="utf-8-sig")))
                if isinstance(scenario_path, (str, Path)) else scenario_path)
    if not isinstance(config_path, (str, Path)):
        return scenario, config_path
    config = read_config(scenario_path, config_path, policy)
    return scenario, configure_policy(scenario, config, policy)


def read_config(scenario_path, config_path, policy):
    sidecar = Path(scenario_path).with_suffix(".config.json") if isinstance(scenario_path, (str, Path)) else None
    if (sidecar and policy != "nearest" and Path(config_path).resolve() == (ROOT / "scenarios/continuous/demo-config.json").resolve()
            and sidecar.exists()):
        config_path = sidecar
    return config_from_dict(loads(Path(config_path).read_text(encoding="utf-8-sig")))


def configure_policy(scenario, config, policy):
    if policy == "nearest":
        return replace(config, exit_policy=policy, strategy_params=None)
    if config.strategy_params is None:
        raise ValueError("新版策略需要包含服务率标定的配置文件")
    rates = []
    for exit_ in scenario.exits:
        rate = next((rate for rate in config.strategy_params.service_rates
                     if math.isclose(rate.width_m, exit_.end_m - exit_.start_m, abs_tol=1e-8)), None)
        if rate is None:
            raise ValueError("当前配置缺少该出口宽度的服务率标定，请选择最近出口策略")
        rates.append(replace(rate, exit_id=exit_.exit_id))
    params = replace(config.strategy_params, service_rates=tuple(rates))
    return replace(config, exit_policy=policy, strategy_params=params)


@dataclass(frozen=True)
class Frame:
    generation: int
    scenario: object = None
    snapshot: object = None
    open_exits: tuple = ()
    playing: bool = False
    result: object = None
    error: str = ""
    movement_version: str = ""
    dt_s: float = 0.0
    preparing: bool = False
    calculated_time_s: float = 0.0
    event_log: tuple = ()
    duration_s: float | None = None
    saving: bool = False
    save_error: str = ""
    diagnostic_path: Path | None = None
    diagnostics_error: str = ""
    series: tuple = ()


class DemoWorker(threading.Thread):
    def __init__(self, output, name):
        super().__init__(daemon=True, name=name)
        self.commands = queue.Queue()
        self.frames = queue.Queue(maxsize=2)
        self.output = Path(output)
        self.generation = -1
        self.playing = False
        self.speed = 1.0

    def submit(self, generation, action, payload=None):
        self.commands.put((generation, action, payload))

    def send_frame(self, frame):
        try:
            self.frames.put_nowait(frame)
        except queue.Full:
            try:
                self.frames.get_nowait()
            except queue.Empty:
                pass
            self.frames.put_nowait(frame)
