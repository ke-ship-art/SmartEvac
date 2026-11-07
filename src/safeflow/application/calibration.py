"""Independent saturated-queue service-rate measurements."""

import math
from dataclasses import dataclass, replace

from .scenarios import room
from ..core.simulation import canonical_hash, run_headless
from ..storage.models import AgentInit, ExitRecord, Scenario, ServiceRate, SimulationConfig, StallConfig


@dataclass(frozen=True, slots=True)
class CalibrationResult:
    calibration_id: str
    rate: ServiceRate
    warmup_s: float
    measurement_start_s: float
    measurement_end_s: float
    departure_count: int
    scenario: Scenario
    config: SimulationConfig
    exit_events: tuple[ExitRecord, ...]
    logical_digest: str


def calibrate_service_rate(width_cells=1, *, speed_m_s=1.0, cell_size_m=0.5, dt_s=0.25, warmup_s=5.0, measurement_s=20.0):
    if type(width_cells) is not int or not 1 <= width_cells <= 4:
        raise ValueError("标定出口宽度必须为 1—4 格")
    if warmup_s < 0 or measurement_s <= 0 or dt_s <= 0 or speed_m_s <= 0:
        raise ValueError("标定参数无效")
    # A fully occupied queue behind every exit cell supplies the entire window.
    scene = room(width_cells + 6, 60, exit_count=1, exit_width=width_cells, scenario_id=f"calibration-w{width_cells}")
    grid = [list(row) for row in scene.grid]
    columns = {x for x, _ in scene.exits[0].cells}
    for y in range(1, 59):
        for x in range(1, scene.width - 1):
            if x not in columns:
                grid[y][x] = 1
    agents = tuple(AgentInit(f"q{i:04d}", x, y, speed_m_s) for i, (x, y) in enumerate((x, y) for y in range(1, 59) for x in sorted(columns)))
    scene = replace(scene, grid=tuple(map(tuple, grid)), agents=agents, cell_size_m=cell_size_m)
    end_step = math.ceil((warmup_s + measurement_s) / dt_s)
    config = SimulationConfig(dt_s=dt_s, max_steps=end_step, stall_config=StallConfig(1000.0, 0.0))
    result = run_headless(scene, config)
    end_s = end_step * dt_s
    count = sum(warmup_s < event.time_s <= end_s for event in result.exit_events)
    # Reject windows that extend beyond the saturated queue or failed runs.
    if result.status != "timeout" or not result.metrics.remaining_count or count == 0:
        raise ValueError("标定窗口未保持排队供给，或没有离场记录")
    identifier = canonical_hash({"scenario": scene, "config": config, "warmup_s": warmup_s, "end_s": end_s})[:20]
    rate = ServiceRate("e1", count / (end_s - warmup_s), identifier, width_cells, speed_m_s, cell_size_m, dt_s)
    return CalibrationResult(identifier, rate, warmup_s, warmup_s, end_s, count, scene, config, result.exit_events, result.logical_digest)


def config_for_strategy(scenario, strategy, seed, calibrations, *, dt_s=0.25, max_steps=2400):
    from ..storage.models import StrategyParams
    rates = ()
    if strategy == "B":
        rates = tuple(replace(calibrations[len(exit_.cells)].rate, exit_id=exit_.exit_id) for exit_ in scenario.exits)
    return SimulationConfig(dt_s=dt_s, max_steps=max_steps, strategy=strategy, motion_seed=seed, strategy_params=StrategyParams(service_rates=rates))
