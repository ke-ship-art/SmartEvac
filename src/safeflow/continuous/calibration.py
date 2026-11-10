"""Independent saturated continuous queues and traceable service rates."""

from dataclasses import dataclass, replace
import math

from .engine import run_continuous_headless
from .models import AgentInit, ContinuousConfig, ContinuousResult, ContinuousScenario, Exit, Rectangle, ServiceRate
from .policies import motion_signature
from ..core.simulation import canonical_hash


@dataclass(frozen=True, slots=True)
class Calibration:
    rate: ServiceRate
    warmup_s: float
    measurement_end_s: float
    departures: int
    result: ContinuousResult


def calibrate(width_m=1.0, *, config=None, speed_m_s=1.0, radius_m=0.2, warmup_s=5.0, measurement_s=20.0):
    config = config or ContinuousConfig()
    values = (width_m, speed_m_s, radius_m, warmup_s, measurement_s)
    if (not all(math.isfinite(value) for value in values) or width_m <= 2 * radius_m
            or not 0 < width_m <= 4 or min(speed_m_s, radius_m, measurement_s) <= 0 or warmup_s < 0):
        raise ValueError("标定宽度、速度、身体半径或测量窗口无效")
    columns = max(1, math.floor(width_m / (2 * radius_m + 0.1)))
    spacing = 2 * radius_m + 0.1
    rows = min(80, 280 // columns, math.floor(98 / spacing))
    height = rows * spacing + 1.0
    left, right = 0.5, width_m + 0.5
    agents = tuple(AgentInit(f"q{row:03d}-{column}", left + (column + 0.5) * width_m / columns,
                            0.5 + radius_m + 0.05 + row * spacing, speed_m_s, radius_m)
                   for row in range(rows) for column in range(columns))
    scene = ContinuousScenario(
        f"calibration-w{width_m:g}", "饱和出口服务率标定", width_m + 1.0, height,
        (Rectangle(0, 0, left, height), Rectangle(right, 0, right + 0.5, height),
         Rectangle(left, height - 0.5, right, height)),
        (Exit("e1", "top", left, right),), agents,
    )
    config = replace(config, exit_policy="nearest", strategy_params=None,
                     max_steps=math.ceil((warmup_s + measurement_s) / config.dt_s), stall_window_s=1000.0)
    result = run_continuous_headless(scene, config)
    end_s = result.step_index * config.dt_s
    count = sum(warmup_s < event.time_s <= end_s for event in result.exit_events)
    if result.status != "timeout" or not result.metrics.remaining_count or count == 0:
        raise ValueError("标定窗口未保持供给或没有有效离场")
    identifier = canonical_hash({"input": result.input_hash, "warmup_s": warmup_s, "end_s": end_s})[:20]
    rate = ServiceRate("e1", width_m, count / (end_s - warmup_s), identifier,
                       motion_signature(config, speed_m_s, radius_m))
    return Calibration(rate, warmup_s, end_s, count, result)


def rates_for(scenario, calibrations):
    rates = []
    for exit_ in scenario.exits:
        width = exit_.end_m - exit_.start_m
        calibration = next((item for item in calibrations if math.isclose(item.rate.width_m, width, abs_tol=1e-8)), None)
        if calibration is None:
            raise ValueError(f"缺少 {width:g} 米出口的服务率标定")
        rates.append(replace(calibration.rate, exit_id=exit_.exit_id))
    return tuple(rates)
